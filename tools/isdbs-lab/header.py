"""ISDB-S 192-symbol headers -> independently RS-verified TMCC information.

Positive signed BPSK I favours coded zero. Feed frame 0..7, pos 0..191;
no symbols from payload/bursts. At least 172 clocks between header blocks;
after frame 7, allow RS completion before beginning the next superframe.
The 96-step Viterbi starts in an unknown state and traces the best endpoint.
Loss/sequence failure drops the superframe and reacquires at frame=pos=0.
"""
from amaranth import Array, Cat, Const, Elaboratable, Module, Mux, Signal, signed, unsigned
from amaranth.lib.memory import Memory
from rs import Rs204


def masks():
    reg = sum((c == "1") << i for i, c in enumerate("100101010000000"))
    def byte():
        nonlocal reg
        out = 0
        for _ in range(8):
            b = ((reg >> 13) ^ (reg >> 14)) & 1
            reg = ((reg << 1) | b) & 32767
            out = (out << 1) | b
        return out
    out = []
    for frame in range(8):
        if frame:
            byte(); byte()  # W1 advances PRBS without XOR.
        out.extend(byte() for _ in range(8))
        byte(); byte()      # W2/W3 also advances PRBS.
    return out


class Rs64(Elaboratable):
    """RS(64,48) via proven RS204, prepending 140 zero shortening bytes.

All 140 corrected prefix bytes must remain zero. Only verified information
is emitted; uncorrectable words produce fail/done without cfg bytes.
"""
    def __init__(self):
        self.i, self.o = Signal(8), Signal(8)
        self.iv, self.ir, self.ov, self.abort = (Signal() for _ in range(4))
        self.done, self.fail = Signal(), Signal()
        self.corrected = Signal(4)

    def elaborate(self, platform):
        m = Module()
        m.submodules.core = core = Rs204()
        pad = Signal(range(141))
        pos = Signal(range(188))
        prefix_bad = Signal()
        m.d.comb += [core.abort.eq(self.abort), core.ready.eq(1),
                     core.iv.eq(Mux(pad < 140, 1, self.iv)),
                     core.i.eq(Mux(pad < 140, 0, self.i)),
                     self.ir.eq((pad == 140) & core.ir),
                     self.ov.eq(core.ov & (pos >= 140) & ~core.bad & ~prefix_bad),
                     self.o.eq(core.o), self.corrected.eq(core.corrected),
                     self.done.eq(core.ov & core.eop),
                     self.fail.eq(self.done & (core.bad | prefix_bad))]
        with m.If(self.abort):
            m.d.sync += [pad.eq(0), pos.eq(0), prefix_bad.eq(0)]
        with m.Else():
            with m.If((pad < 140) & core.ir):
                m.d.sync += pad.eq(pad + 1)
            with m.If(core.ov):
                with m.If((pos < 140) & (core.o != 0)):
                    m.d.sync += prefix_bad.eq(1)
                with m.If(core.eop):
                    m.d.sync += [pad.eq(0), pos.eq(0), prefix_bad.eq(0)]
                with m.Else():
                    m.d.sync += pos.eq(pos + 1)
        return m


class Header(Elaboratable):
    def __init__(self, qualified=False, *, paired=False):
        self.branches = [Signal(signed(14), name=f"pair{k}") for k in range(4)] if paired else None
        # Only for an upstream detector independently qualifying both coded tails.
        self.qualified = qualified
        self.abort, self.iv = Signal(), Signal()
        self.frame, self.pos, self.i = Signal(3), Signal(8), Signal(signed(12))
        self.cfg, self.cfg_valid = Signal(8), Signal()
        self.done, self.fail, self.corrected = Signal(), Signal(), Signal(4)
        self.header_valid, self.header_frame, self.header_bytes = Signal(), Signal(3), Signal(96)
        self.rs_byte, self.rs_valid = Signal(8), Signal()

    def elaborate(self, platform):
        m = Module()
        m.submodules.rs = rs = Rs64()
        WAIT, CAPTURE, SCAN, PRIME, TRACE, CHECK, DRAIN = range(7)
        state = Signal(range(7))
        expected_pos = Signal(8)
        expected_frame, frame = Signal(3), Signal(3)
        collecting = Signal()
        lx = Signal(signed(12))
        # No modulo metric comparison: 192 * max(abs(i)) < 2**19.
        pm = Array(Signal(signed(20), name=f"hpm{k}") for k in range(64))
        loss = Signal()
        reach = Signal(64, init=(1<<64)-1)
        known = (self.pos < 32) | (self.pos >= 160)
        word = Mux(self.pos < 32, 0x1B95, Mux(frame == 0, 0xA340, 0x5CBF))
        allowed = Mux(word.bit_select(~self.pos[1:5], 1), Const(0xffffffff00000000,64),
                      Const(0xffffffff,64))
        if self.qualified:
            # 16 known bits at each end. Explicit reachability avoids a
            # finite negative sentinel leaking into a noisy survivor.
            with m.If((state == WAIT) | self.abort | loss):
                m.d.sync += reach.eq((1<<64)-1)
            with m.Elif((state == CAPTURE) & self.iv & self.pos[0]):
                pred = Cat(*(reach[2*j:2*j+2].any() for j in range(32)))
                m.d.sync += reach.eq(Cat(pred,pred) & Mux(known,allowed,Const((1<<64)-1,64)))
        decision = Signal(64)
        m.submodules.history = history = Memory(shape=unsigned(64), depth=96, init=[])
        put, get = history.write_port(), history.read_port()
        scan, best_state, trace_state = Signal(6), Signal(6), Signal(6)
        best = Signal(signed(20))
        index = Signal(range(96))
        bitpos = Signal(range(96))
        decoded = Signal(96)
        bpos = Signal(3)
        accept = (state == CAPTURE) & self.iv & (self.pos == expected_pos) & (self.frame == frame)
        m.d.comb += [bitpos.eq(95-index), put.en.eq(accept & self.pos[0] & ~self.abort),
                     put.addr.eq(self.pos[1:]), put.data.eq(decision),
                     get.en.eq((state == PRIME) | ((state == TRACE) & (index != 0))),
                     get.addr.eq(Mux(state == PRIME, 95, index - 1)),
                     rs.abort.eq(self.abort | loss), rs.iv.eq((state == DRAIN) & ~loss & ~self.abort),
                     rs.i.eq(Array(decoded[72-8*k:80-8*k] for k in range(8))[bpos] ^
                             Array(Const(v, 8) for v in masks())[Cat(bpos, frame)]),
                     self.cfg.eq(rs.o), self.cfg_valid.eq(rs.ov & ~self.abort & ~loss),
                     self.done.eq(rs.done & ~self.abort & ~loss),
                     self.corrected.eq(rs.corrected),
                     self.header_bytes.eq(decoded), self.header_frame.eq(frame),
                     self.header_valid.eq((state == CHECK) & ~loss & ~self.abort),
                     self.rs_byte.eq(rs.i), self.rs_valid.eq(rs.iv & rs.ir)]
        for ns in range(64):
            p = (ns & 31) << 1
            window = ns << 1
            x, y = (window & 0o171).bit_count() & 1, (window & 0o133).bit_count() & 1
            branch = Signal(signed(14), name=f"hbranch{ns}")
            a, b = Signal(signed(20)), Signal(signed(20))
            pair = self.branches[2*x+y] if self.branches is not None else (
                (-lx if x else lx) + (-self.i if y else self.i))
            m.d.comb += [branch.eq(pair),
                         a.eq(pm[p] + branch), b.eq(pm[p+1] - branch),
                         decision[ns].eq((reach[p+1] & (~reach[p] | (b > a))) if self.qualified else b > a)]
            with m.If(put.en):
                m.d.sync += pm[ns].eq(Mux(decision[ns], b, a))
        # Malformed input or a decoded word mismatch invalidates the epoch.
        with m.If((state == CAPTURE) & self.iv & ~accept):
            m.d.comb += loss.eq(1)
        with m.If((state != WAIT) & (state != CAPTURE) & self.iv):
            m.d.comb += loss.eq(1)
        with m.If(state == CHECK):
            with m.If((decoded[80:96] != 0x1B95) | (decoded[:16] != Mux(frame == 0, 0xA340, 0x5CBF))):
                m.d.comb += loss.eq(1)
        with m.If((state == WAIT) & self.iv & collecting &
                  ((self.pos != 0) | (self.frame != expected_frame))):
            m.d.comb += loss.eq(1)
        m.d.sync += self.fail.eq(loss | rs.fail)
        with m.If(self.abort | loss | rs.fail):
            m.d.sync += [state.eq(WAIT), collecting.eq(0), expected_frame.eq(0)]
            with m.If(self.abort):
                m.d.sync += self.fail.eq(0)
            with m.Elif(loss & self.iv & (self.pos == 0) & (self.frame == 0)):
                # A newly found W2 is already the recovery point. Do not
                # discard it merely because the previous epoch was short.
                m.d.sync += [lx.eq(self.i), expected_pos.eq(1), frame.eq(0),
                             state.eq(CAPTURE), collecting.eq(1)]
                for metric in pm:
                    m.d.sync += metric.eq(0)
        with m.Else():
            with m.Switch(state):
                with m.Case(WAIT):
                    with m.If(self.iv & (self.pos == 0) & (collecting | (self.frame == 0))):
                        m.d.sync += [lx.eq(self.i), expected_pos.eq(1), frame.eq(self.frame),
                                     state.eq(CAPTURE), collecting.eq(1)]
                        for metric in pm:
                            m.d.sync += metric.eq(0)
                with m.Case(CAPTURE):
                    with m.If(accept):
                        m.d.sync += expected_pos.eq(expected_pos + 1)
                        with m.If(~self.pos[0]):
                            m.d.sync += lx.eq(self.i)
                        with m.If(self.pos == 191):
                            m.d.sync += [state.eq(PRIME if self.qualified else SCAN), scan.eq(0)]
                with m.Case(SCAN):
                    with m.If((scan == 0) | (pm[scan] > best)):
                        m.d.sync += [best.eq(pm[scan]), best_state.eq(scan)]
                    with m.If(scan == 63):
                        m.d.sync += state.eq(PRIME)
                    with m.Else():
                        m.d.sync += scan.eq(scan + 1)
                with m.Case(PRIME):
                    # Last six inputs of a verified W2/W3 imply state 0/63.
                    start = Mux(frame == 0, 0, 63) if self.qualified else best_state
                    m.d.sync += [trace_state.eq(start), index.eq(95), state.eq(TRACE)]
                with m.Case(TRACE):
                    m.d.sync += [decoded.bit_select(bitpos, 1).eq(trace_state[5]),
                                 trace_state.eq(Cat(get.data.bit_select(trace_state, 1), trace_state[:5]))]
                    with m.If(index == 0):
                        m.d.sync += state.eq(CHECK)
                    with m.Else():
                        m.d.sync += index.eq(index - 1)
                with m.Case(CHECK):
                    m.d.sync += [state.eq(DRAIN), bpos.eq(0)]
                with m.Case(DRAIN):
                    with m.If(rs.ir):
                        with m.If(bpos == 7):
                            m.d.sync += [state.eq(WAIT), expected_frame.eq(frame + 1)]
                        with m.Else():
                            m.d.sync += bpos.eq(bpos + 1)
        return m
