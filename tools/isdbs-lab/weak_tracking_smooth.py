"""Five-pilot weighted local linear fit; bounded phase arithmetic and memory."""
from fractions import Fraction
from amaranth import Array, Cat, Const, Elaboratable, Module, Mux, Signal, signed
from amaranth.lib.memory import Memory


def coefficients():
    # Twice the actual centre positions, avoiding floating point in the fit.
    times = [43, 363] + [793 + 414*k for k in range(192)]
    out = []
    for centre in range(194):
        def time(j):
            f, k = divmod(j,194)
            return times[k] + f*79872
        x = [time(j)-time(centre) for j in range(centre-2,centre+3)]
        w = [5 if j % 194 < 2 else 1 for j in range(centre-2,centre+3)]
        s0, s1, s2 = sum(w), sum(a*b for a,b in zip(w,x)), sum(a*b*b for a,b in zip(w,x))
        fit = [Fraction(a*(s2-s1*b),s0*s2-s1*s1) for a,b in zip(w,x)]
        assert sum(fit)==1 and sum(a*b for a,b in zip(fit,x))==0
        # Centre's offset is zero, so its coefficient need not be stored.
        out.extend(round(fit[k]*65536) for k in (0,1,3,4))
    return out


class AngleSmooth(Elaboratable):
    """Angles in 2**18 units/turn, address = frame_parity * 194 + pilot.

    Input pilots are consecutive and at least 16 clocks apart. Output is the
    centre pilot two measurements behind. Startup pilots 0/1 pass unchanged.
    Neighbor angle differences must be within +/- half a turn.
    """
    def __init__(self):
        self.iv, self.abort = Signal(), Signal()
        self.angle, self.addr = Signal(18), Signal(9)
        self.ov, self.oangle, self.oaddr = Signal(), Signal(18), Signal(9)

    def elaborate(self, platform):
        m = Module()
        hist = [Signal(18,name=f"history{k}") for k in range(4)]
        addr = [Signal(9,name=f"address{k}") for k in range(4)]
        count = Signal(range(5))
        diffs = [Signal(signed(18),name=f"difference{k}") for k in range(4)]
        for d,a,b in zip(diffs,[hist[2],hist[1],hist[0],self.angle],[hist[3],hist[2],hist[1],hist[0]]):
            m.d.comb += d.eq(a-b)
        offsets = Array(Signal(signed(21),name=f"offset{k}") for k in range(4))
        base, dest, row = Signal(18), Signal(9), Signal(10)
        step, state = Signal(2), Signal(2)
        acc = Signal(signed(41))
        operand = Signal(signed(21))
        m.submodules.coefficients = rom = Memory(shape=signed(18),depth=776,init=coefficients())
        rd = rom.read_port()
        m.d.comb += [rd.en.eq(state==1),rd.addr.eq(row+step)]
        m.d.sync += self.ov.eq(0)
        with m.If(self.iv):
            for k in range(4):
                m.d.sync += [hist[k].eq(self.angle if k==0 else hist[k-1]),
                             addr[k].eq(self.addr if k==0 else addr[k-1])]
            with m.If(count<4):
                m.d.sync += count.eq(count+1)
            with m.If(count<2):
                m.d.sync += [self.ov.eq(1),self.oangle.eq(self.angle),self.oaddr.eq(self.addr)]
            with m.If(count>=4):
                m.d.sync += [offsets[0].eq(-diffs[0]-diffs[1]),offsets[1].eq(-diffs[1]),
                             offsets[2].eq(diffs[2]),offsets[3].eq(diffs[2]+diffs[3]),
                             base.eq(hist[1]),dest.eq(addr[1]),
                             row.eq(Mux(addr[1]>=194,addr[1]-194,addr[1])*4),
                             acc.eq(0),step.eq(0),state.eq(1)]
        with m.Switch(state):
            with m.Case(1):
                m.d.sync += [operand.eq(offsets[step]),state.eq(2)]
            with m.Case(2):
                m.d.sync += [acc.eq(acc+operand*rd.data),state.eq(3)]
            with m.Case(3):
                with m.If(step==3):
                    m.d.sync += [self.ov.eq(1),self.oangle.eq(base+((acc+32768)>>16)),
                                 self.oaddr.eq(dest),state.eq(0)]
                with m.Else():
                    m.d.sync += [step.eq(step+1),state.eq(1)]
        with m.If(self.abort):
            m.d.sync += [count.eq(0),state.eq(0),self.ov.eq(0)]
        return m
