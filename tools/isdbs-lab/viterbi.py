"""Full-slot ISDB-S TC8PSK: one 64-way ACS, bounded traceback, matched C2."""
from amaranth import Array, Cat, Const, Elaboratable, Module, Mux, Signal, unsigned
from amaranth.lib.memory import Memory
from amaranth.lib.fifo import SyncFIFOBuffered
from amaranth.hdl import ResetInserter, EnableInserter
from metric import Metric
from outer import Outer

MAIN = 38976
BLOCK, LOOK = 4096, 128
DEPTH = BLOCK + LOOK
WIDTH = 16


def sub(a, b):
    """Modular signed difference. Path spread <= 6 * 2896, plus one branch."""
    return (a - b)[:WIDTH].as_signed()


def xy(window):
    return 2 * ((window & 0o171).bit_count() & 1) + ((window & 0o133).bit_count() & 1)


class Viterbi(Elaboratable):
    """One accepted metric per step. Reset/abort before the first W2 main symbol."""
    def __init__(self):
        self.mag = [Signal(12, name=f"mag{i}") for i in range(4)]
        self.sign = Signal(4)
        self.iv, self.ir = Signal(), Signal()
        self.o, self.ov, self.ready = Signal(8), Signal(), Signal()
        self.frame = Signal(3)
        self.frame_end = Signal()
        self.decision = Signal(64)

    def elaborate(self, platform):
        m = Module()
        pm = Array(Signal(WIDTH, name=f"pm{k}") for k in range(64))
        reachable = Signal(64, init=1)
        count = Signal(range(MAIN))
        fill = Signal(range(DEPTH))
        head = Signal(range(DEPTH))
        trace_addr = Signal.like(head)
        remaining = Signal(range(DEPTH+1))
        final = Signal()
        best, scan, state = Signal(WIDTH), Signal(7), Signal(6)
        # Decision and all 4 signs travel in the SAME BRAM row.
        m.submodules.history = hist = Memory(shape=unsigned(68), depth=DEPTH, init=[])
        put, get = hist.write_port(), hist.read_port()
        m.submodules.reorder = buf = Memory(shape=unsigned(8), depth=BLOCK//4, init=[])
        store, fetch = buf.write_port(), buf.read_port()
        out_pos = Signal(10)
        last_byte = Signal(10)
        pack = Signal(6)
        issue = Signal()
        m.d.comb += [put.en.eq(self.iv & self.ir), put.addr.eq(head),
                     put.data.eq(Cat(self.decision, self.sign)), get.en.eq(issue),
                     get.addr.eq(trace_addr), fetch.addr.eq(out_pos), fetch.en.eq(0),
                     store.en.eq(0), self.o.eq(fetch.data)]
        # Ties select the even predecessor, including after a modulo wrap.
        next_valid = []
        for ns in range(64):
            s = (ns & 31) << 1
            key = xy((ns << 1))
            a, b = Signal(WIDTH), Signal(WIDTH)
            pick = self.decision[ns]
            m.d.comb += [a.eq(pm[s] + self.mag[key]), b.eq(pm[s+1] + self.mag[key ^ 3]),
                         pick.eq(reachable[s+1] & (~reachable[s] | (sub(b,a)>0)))]
            next_valid.append(reachable[s] | reachable[s+1])
            with m.If(put.en):
                m.d.sync += pm[ns].eq(Mux(pick,b,a))
        # Backtracking ns implies B0=ns[5]. Its survivor selects the seventh
        # encoder bit; the resulting XY selects this step's uncoded B1 sign.
        odd = get.data[:64].bit_select(state,1)
        window = Cat(odd,state)
        branch = Cat((window & 0o133).xor(), (window & 0o171).xor())
        pair = Cat(state[5],get.data[64:].bit_select(branch,1))
        index = Signal(13)
        m.d.comb += [index.eq(remaining-1), store.addr.eq(index[2:12]),
                     store.data.eq(Cat(pack,pair))]
        with m.FSM():
            with m.State("ACS"):
                m.d.comb += self.ir.eq(1)
                with m.If(put.en):
                    m.d.sync += [head.eq(Mux(head==DEPTH-1,0,head+1)),
                                 reachable.eq(Cat(*next_valid))]
                    with m.If((fill==DEPTH-1) | (count==MAIN-1)):
                        m.d.sync += [remaining.eq(fill+1), final.eq(count==MAIN-1),
                                     trace_addr.eq(head), scan.eq(0), fill.eq(LOOK),
                                     last_byte.eq(Mux(count==MAIN-1,fill[2:12],BLOCK//4-1))]
                        m.next = "MAX"
                    with m.Else():
                        m.d.sync += fill.eq(fill+1)
                    m.d.sync += count.eq(count+1)
            with m.State("MAX"):
                # W1 contributes zero branch evidence: its known bits merge
                # paths to the maximum terminal score, lowest state on ties.
                candidate = Signal(WIDTH)
                # Register the 64:1 read before the modular comparison.
                # At scan=64 consume the final state; ties keep the lower index.
                m.d.sync += [candidate.eq(pm[scan[:6]]), scan.eq(scan+1)]
                with m.If((scan==1) | ((scan!=0) & (sub(candidate,best)>0))):
                    m.d.sync += [best.eq(candidate),state.eq(scan-1)]
                with m.If(scan==64):
                    m.next = "PRIME"
            with m.State("PRIME"):
                m.d.comb += issue.eq(1)
                m.d.sync += trace_addr.eq(Mux(trace_addr==0,DEPTH-1,trace_addr-1))
                m.next = "TRACE"
            with m.State("TRACE"):
                m.d.comb += [issue.eq(remaining!=1),
                             store.en.eq((remaining<=BLOCK) & (index[:2]==0))]
                m.d.sync += [state.eq(window[:6]), pack.eq(Cat(pack[2:],pair)),
                             remaining.eq(remaining-1),
                             trace_addr.eq(Mux(trace_addr==0,DEPTH-1,trace_addr-1))]
                with m.If(remaining==1):
                    m.d.sync += out_pos.eq(0)
                    m.next = "READ"
            with m.State("READ"):
                m.d.comb += fetch.en.eq(1)
                m.next = "DRAIN"
            with m.State("DRAIN"):
                m.d.comb += [self.ov.eq(1), self.frame_end.eq(final & (out_pos==last_byte))]
                with m.If(self.ready):
                    with m.If(out_pos==last_byte):
                        with m.If(final):
                            # W2 0xA340 -> 0; W3 0x5CBF -> 63 (last six bits).
                            m.d.sync += [self.frame.eq(self.frame+1), count.eq(0), fill.eq(0),
                                         head.eq(0), reachable.eq(Mux(self.frame==7,1,Const(1<<63,64)))]
                        m.next = "ACS"
                    with m.Else():
                        m.d.comb += [fetch.en.eq(1),fetch.addr.eq(out_pos+1)]
                        m.d.sync += out_pos.eq(out_pos+1)
        return m


class Chain(Elaboratable):
    """Main symbols only. If continuous input overflows, discard through next W2."""
    def __init__(self, with_rs=False, *, metric_factory=Metric):
        self.metric_factory = metric_factory
        self.with_rs = with_rs
        self.i, self.q = Signal(12), Signal(12)
        self.iv, self.ir, self.abort = Signal(), Signal(), Signal()
        self.o, self.ov, self.ready = Signal(8), Signal(), Signal()
        self.frame, self.slot, self.sync, self.last = Signal(3), Signal(6), Signal(), Signal()
        self.level = Signal(12)
        self.full = Signal()
        self.inner, self.taken, self.frame_end = Signal(8), Signal(), Signal()
        self.pre, self.pre_taken = Signal(8), Signal()
        self.acs, self.path = Signal(), Signal(64)
        if with_rs:
            self.bad, self.corrected = Signal(), Signal(4)

    def elaborate(self, platform):
        m = Module()
        fifo = SyncFIFOBuffered(width=24, depth=2049)
        metric, vit, outer = self.metric_factory(), Viterbi(), Outer()
        for name, unit in (("fifo",fifo),("metric",EnableInserter(vit.ir)(metric)),("vit",vit)):
            m.submodules[name] = ResetInserter(self.abort)(unit)
        m.submodules.outer = outer
        # Freeze the registered metric (including the next block's first sample)
        # and stop popping the FIFO while the decoder traces and drains.
        pop = Signal()
        m.d.comb += [self.ir.eq(fifo.w_rdy & ~self.abort), fifo.w_en.eq(self.iv & self.ir),
                     fifo.w_data.eq(Cat(self.i,self.q)), self.level.eq(fifo.level),
                     self.full.eq(~fifo.w_rdy),
                     pop.eq(fifo.r_rdy & vit.ir & ~self.abort),fifo.r_en.eq(pop),
                     metric.i.eq(fifo.r_data[:12]),metric.q.eq(fifo.r_data[12:]),
                     metric.valid.eq(pop),vit.iv.eq(metric.out_valid),vit.sign.eq(metric.c2),
                     self.acs.eq(vit.iv & vit.ir & ~self.abort),self.path.eq(vit.decision),
                     outer.abort.eq(self.abort),outer.i.eq(vit.o),outer.iv.eq(vit.ov),
                     vit.ready.eq(outer.ir),self.inner.eq(vit.o),self.taken.eq(vit.ov & vit.ready),
                     self.frame_end.eq(vit.frame_end),self.pre.eq(outer.o),
                     self.pre_taken.eq(outer.ov & outer.ready & ~self.abort)]
        for a,b in zip(vit.mag,metric.mag):
            m.d.comb += a.eq(b)
        if self.with_rs:
            from rs import Rs204
            m.submodules.rs = rs = Rs204()
            m.d.comb += [rs.i.eq(outer.o),rs.iv.eq(outer.ov),outer.ready.eq(rs.ir),
                         rs.tag.eq(Cat(outer.slot,outer.frame)),rs.abort.eq(self.abort),
                         self.o.eq(rs.o),self.ov.eq(rs.ov & ~self.abort),rs.ready.eq(self.ready),
                         self.sync.eq(rs.sop),self.last.eq(rs.eop & (rs.otag==495)),
                         self.frame.eq(rs.otag[6:]),self.slot.eq(rs.otag[:6]),
                         self.bad.eq(rs.bad),self.corrected.eq(rs.corrected)]
        else:
            m.d.comb += [self.o.eq(outer.o),self.ov.eq(outer.ov & ~self.abort),
                         outer.ready.eq(self.ready),self.sync.eq(outer.sync),self.last.eq(outer.last),
                         self.frame.eq(outer.frame),self.slot.eq(outer.slot)]
        return m
