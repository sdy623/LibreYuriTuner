"""Static, RS-verified TMCC information + main symbols -> tagged TS bytes."""
from amaranth import Array, Cat, Elaboratable, Module, Signal
from metric import Metric
from viterbi import Chain


class Service(Elaboratable):
    """No input flow control: a lost symbol invalidates the whole epoch.

    Load 48 validated bytes MSB first, then start at W2's first main symbol.
    Missing/changed TMCC or lost upstream lock must assert abort. Only the
    48-slot TC8PSK mode is accepted. Discard partial TS on discontinuity.
    """
    def __init__(self, taps=None, *, metric_factory=Metric):
        self.metric_factory = metric_factory
        self.taps = taps
        self.cfg, self.cfg_valid, self.active = Signal(8), Signal(), Signal()
        self.reject, self.gap, self.abort = Signal(), Signal(), Signal()
        self.i, self.q, self.iv = Signal(12), Signal(12), Signal()
        self.ready, self.ov, self.o = Signal(), Signal(), Signal(8)
        self.tsid, self.sop, self.last = Signal(16), Signal(), Signal()
        self.last_slot = Signal(range(48), init=47)
        self.bad, self.corrected = Signal(), Signal(4)
        self.level = Signal(12)
        self.overruns, self.packets, self.failed = Signal(32), Signal(32), Signal(32)

    def elaborate(self, platform):
        m = Module()
        m.submodules.core = core = Chain(True, metric_factory=self.metric_factory)
        if self.taps is not None:
            for name, port in self.taps.items():
                m.d.comb += port.eq(getattr(core, name))
        # Only bits 0..316 are needed; shift all bytes so numbering is explicit.
        bits = Signal(384)
        pos = Signal(range(48))
        word = Cat(self.cfg,bits[:376])
        def field(start,width):
            return bits[384-start-width:384-start]
        rel = Array(field(45+3*s,3) for s in range(48))
        ids = Array(field(189+16*t,16) for t in range(8))
        # core.ir itself is masked by abort. Use the raw FIFO full flag
        # for overrun detection to avoid feeding abort back into ready.
        over = self.active & self.iv & core.full & ~self.abort
        reset = self.abort | over
        # All 48 slots traverse the decoder and interleaver. Sink only
        # unassigned packets here; never advance tagged data on a stall.
        slot_id = ids[rel[core.slot]]
        assigned = slot_id != 0xffff
        byte = Signal(range(188))
        m.d.comb += [core.abort.eq(reset),core.iv.eq(self.active & self.iv),
                     core.i.eq(self.i),core.q.eq(self.q),core.ready.eq(self.ready | ~assigned),
                     self.level.eq(core.level),self.o.eq(core.o),self.ov.eq(core.ov & assigned),
                     self.sop.eq(core.sync),
                     self.last.eq((core.frame == 7) & (core.slot == self.last_slot) & (byte == 187)),
                     self.bad.eq(core.bad),self.corrected.eq(core.corrected),
                     self.tsid.eq(slot_id),self.gap.eq(reset)]
        with m.If(reset):
            m.d.sync += [self.active.eq(0),pos.eq(0),self.reject.eq(0)]
            with m.If(over):
                m.d.sync += self.overruns.eq(self.overruns+1)
        with m.Elif(~self.active & self.cfg_valid):
            m.d.sync += bits.eq(word)
            with m.If(pos==47):
                # Combination 0: word 0111 and 48 slots. No other slots.
                ok = ((word[375:379]==7) & (word[369:375]==48) &
                      (word[359:365]==0) & (word[349:355]==0) & (word[339:345]==0))
                m.d.sync += [self.active.eq(ok), self.reject.eq(~ok),pos.eq(0)]
            with m.Else():
                m.d.sync += pos.eq(pos+1)
        with m.If(reset):
            m.d.sync += byte.eq(0)
        with m.Elif(self.ov & self.ready):
            with m.If(byte==187):
                m.d.sync += [byte.eq(0),self.packets.eq(self.packets+1),
                             self.failed.eq(self.failed+core.bad)]
            with m.Else():
                m.d.sync += byte.eq(byte+1)
        return m
