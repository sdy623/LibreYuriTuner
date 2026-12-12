"""Three enabled clocks; sign and validity stall with all four likelihoods."""
from amaranth import Module, Mux, Signal, signed
from metric import Metric


class PipelineMetric(Metric):
    def __init__(self, *, marginal=False):
        super().__init__()
        self.marginal = marginal

    def elaborate(self, platform):
        m = Module()
        v1, v2 = Signal(), Signal()
        m.d.sync += [v1.eq(self.valid), v2.eq(v1), self.out_valid.eq(v2)]
        for k, value in enumerate((self.i, self.q-self.i, self.i+self.q, self.q)):
            a, b = Signal(signed(14)), Signal(13)
            sign = Signal()
            m.d.sync += [a.eq(value), b.eq(abs(a)), sign.eq(a < 0), self.c2[k].eq(sign)]
            score = b if k in (0, 3) else (b * 23170 + 16384) >> 15
            # Optional low-projection approximation to marginalizing +/-C2.
            # The survivor still carries the ML sign, not a modified sign bit.
            if self.marginal:
                score = Mux(score < 128, (score + 128) >> 1, score)
            m.d.sync += self.mag[k].eq(score)
        return m
