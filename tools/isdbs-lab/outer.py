"""Traditional ISDB-S, 48 transmitted slots only: Viterbi bytes -> RS words."""
import argparse
from pathlib import Path
from amaranth import Cat, Elaboratable, Module, Mux, Signal, unsigned
from amaranth.lib.memory import Memory
from amaranth.back import rtlil
from amaranth.sim import Simulator

N = 8 * 48 * 203
M = 8 * 48 * 204
SEED = int("100101010000000"[::-1], 2)  # bit 0 = stage 1


class Outer(Elaboratable):
    """Single clock. Abort drops both banks; next accepted byte starts a superframe."""
    def __init__(self):
        self.i, self.o = Signal(8), Signal(8)
        self.iv, self.ir, self.ov, self.ready, self.abort = (Signal() for _ in range(5))
        self.sync, self.last = Signal(), Signal()
        self.frame, self.slot = Signal(3), Signal(6)

    def elaborate(self, platform):
        m = Module()
        m.submodules.store = store = Memory(shape=unsigned(8), depth=N*2, init=[])
        wr, rd = store.write_port(), store.read_port()
        full = Signal(2)
        w, r = Signal(), Signal()
        pos = Signal(range(N))
        f, slot, byte = Signal(3), Signal(range(48)), Signal(range(204))
        # For source row f, byte j of a slot, read matrix index 8*j+f.
        # Walk the 8 x 203 matrix by additions, not a divider.
        col, row = Signal(range(203)), Signal(3)
        state = Signal(15, init=SEED)
        mask = Cat(*(state[13-k] ^ state[14-k] for k in reversed(range(8))))
        issue = full.bit_select(r, 1) & (~self.ov | self.ready) & ~self.abort
        first = (byte == 0) & (slot == 0) & (f == 0)
        final = (byte == 203) & (slot == 47) & (f == 7)
        key = Signal(8)
        m.d.comb += [
            self.ir.eq(~full.bit_select(w, 1) & ~self.abort),
            wr.en.eq(self.ir & self.iv), wr.addr.eq(Mux(w, N, 0) + pos), wr.data.eq(self.i),
            rd.en.eq(issue & (byte != 0)),
            rd.addr.eq(Mux(r, N, 0) + row * 9744 + slot * 203 + col),
            self.o.eq(Mux(self.sync, 0x47, rd.data ^ key)),
        ]
        with m.If(self.abort):
            m.d.sync += [s.eq(s.init) for s in (full,w,r,pos,f,slot,byte,col,row,state,self.ov)]
        with m.Else():
            with m.If(wr.en):
                with m.If(pos == N-1):
                    m.d.sync += [pos.eq(0),full.bit_select(w,1).eq(1),w.eq(~w)]
                with m.Else():
                    m.d.sync += pos.eq(pos+1)
            with m.If(self.ready):
                m.d.sync += self.ov.eq(0)
            with m.If(issue):
                m.d.sync += [self.ov.eq(1), self.sync.eq(byte==0), self.last.eq(final),
                             self.frame.eq(f), self.slot.eq(slot), key.eq(mask)]
                # Sync bytes after the very first advance PRBS but are not XORed.
                with m.If(final):
                    m.d.sync += [state.eq(SEED),full.bit_select(r,1).eq(0),r.eq(~r)]
                with m.Elif(~first):
                    m.d.sync += state.eq(Cat(mask,state[:7]))
                with m.If(byte == 203):
                    m.d.sync += [byte.eq(0),row.eq(0)]
                    with m.If(slot == 47):
                        m.d.sync += [slot.eq(0),f.eq(f+1),col.eq((f+1)[:3])]
                    with m.Else():
                        m.d.sync += [slot.eq(slot+1),col.eq(f)]
                with m.Else():
                    m.d.sync += byte.eq(byte+1)
                    with m.If(byte != 0):
                        with m.If(col >= 195):
                            m.d.sync += [col.eq(col-195),row.eq(row+1)]
                        with m.Else():
                            m.d.sync += col.eq(col+8)
        return m


def simulate(folder):
    src = (folder/"inner.bin").read_bytes()[:3*N]
    ref = (folder/"pre-rs.bin").read_bytes()[:3*M]
    assert len(src)==3*N and len(ref)==3*M
    dut=Outer()
    sim=Simulator(dut)
    sim.add_clock(1e-8)

    async def bench(ctx):
        ctx.set(dut.iv,1)
        for _ in range(31):
            await ctx.tick()
        ctx.set(dut.abort,1)
        await ctx.tick()
        ctx.set(dut.abort,0)
        put=got=blocked=0
        pending=False
        held=None
        for cycle in range(6*N):
            # Deterministic gaps on both sides; keep pending input stable until accepted.
            valid = put<len(src) and (cycle%97!=0 or pending)
            ready = cycle%11!=3
            ctx.set(dut.iv,valid)
            ctx.set(dut.i,src[put] if put<len(src) else 0)
            ctx.set(dut.ready,ready)
            _,_,ir,ov,x,sync,last,f,slot=await ctx.tick().sample(
                dut.ir,dut.ov,dut.o,dut.sync,dut.last,dut.frame,dut.slot)
            pending=valid and not ir
            blocked+=int(pending)
            put+=int(valid and ir)
            item=(x,sync,last,f,slot)
            if held is not None:
                assert ov and item==held
            held=item if ov and not ready else None
            if ov and ready:
                want=(ref[got],int(got%204==0),int(got%M==M-1),(got//(204*48))%8,(got//204)%48)
                assert item==want,(cycle,got,item,want)
                got+=1
                if got==len(ref):
                    assert put==len(src) and blocked>0
                    ctx.set(dut.iv,0)
                    await ctx.tick()
                    assert not ctx.get(dut.ov)
                    print(f"PASS cycles={cycle+1} input={put} output={got} stalls={blocked} codewords={got//204}")
                    return
        raise AssertionError("drain timeout")

    sim.add_testbench(bench)
    sim.run()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    parser.add_argument("--emit",action="store_true")
    args=parser.parse_args()
    if args.emit:
        top=Outer()
        ports = {name: (value, None) for name, value in vars(top).items() if isinstance(value, Signal)}
        (args.folder/"outer.il").write_text(rtlil.convert(top,name="outer",ports=ports),newline="\n")
    else:
        simulate(args.folder)
