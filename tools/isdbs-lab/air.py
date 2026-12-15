"""One clock, ADC samples in; no frame, carrier or configuration side channel."""
from amaranth import Elaboratable, Module, Signal, signed, ResetInserter
from iqtap import IQTop
from acquire import Acquire
from tracking import Tracking
from header import Header
from air_epoch import Epoch
from service import Service
from metric import Metric


class Air(Elaboratable):
    def __init__(self, params=None, *, syncer=Acquire, carrier=Tracking, qualified=False,
                 front_factory=IQTop, metric_factory=Metric):
        self.front_factory, self.metric_factory = front_factory, metric_factory
        self.params = params
        self.syncer, self.carrier, self.qualified = syncer, carrier, qualified
        self.iv, self.i, self.q = Signal(), Signal(signed(16)), Signal(signed(16))
        self.restart, self.accept, self.ready = Signal(), Signal(), Signal()
        # Single-direction probes. No verification memory in the design.
        self.zv, self.zi, self.zq = Signal(), Signal(signed(16)), Signal(signed(16))
        self.av, self.af, self.ap = Signal(), Signal(3), Signal(16)
        self.ai, self.aq = Signal(signed(16)), Signal(signed(16))
        self.hv, self.hp, self.hf, self.hi = Signal(), Signal(8), Signal(3), Signal(signed(12))
        self.cfg, self.cv, self.hfail, self.hcorr = Signal(8), Signal(), Signal(), Signal(4)
        self.mv, self.mp, self.mf = Signal(), Signal(16), Signal(3)
        self.mi, self.mq = Signal(signed(12)), Signal(signed(12))
        self.take, self.armed, self.active = Signal(), Signal(), Signal()
        self.locked, self.lost, self.gap, self.invalid = Signal(), Signal(), Signal(), Signal()
        self.taken, self.inner, self.pre_taken, self.pre = Signal(), Signal(8), Signal(), Signal(8)
        self.ov, self.o, self.sop, self.last, self.tsid = Signal(), Signal(8), Signal(), Signal(), Signal(16)
        self.bad, self.corrected, self.level = Signal(), Signal(4), Signal(12)
        self.packets, self.overruns, self.failed = Signal(32), Signal(32), Signal(32)
        self.losses, self.tmcc_errors, self.rejected = Signal(32), Signal(32), Signal(32)

    def elaborate(self, platform):
        m = Module()
        front = self.front_factory(self.params)
        m.submodules.front = ResetInserter(self.restart)(front)
        m.submodules.syncer = a = self.syncer()
        m.submodules.carrier = t = self.carrier()
        m.submodules.header = h = Header(qualified=self.qualified, paired=True)
        m.submodules.epoch = e = Epoch()
        m.submodules.service = s = Service({k:getattr(self,k) for k in
                                          ("taken", "inner", "pre_taken", "pre")}, metric_factory=self.metric_factory)
        loss = self.restart | a.lost
        # Break the shortened-RS position -> config compare -> global flush
        # path. Loss must invalidate both a pending byte and the incoming one.
        cfg, cv = Signal(8), Signal()
        # Keep clipping logic off the 64 parallel header ACS paths.
        # Each odd symbol uses the last accepted even symbol, including when
        # the input has bubbles. Header checks the positions before writing.
        even = Signal(signed(12))
        with m.If(t.hv & ~t.hp[0] & ~loss):
            m.d.sync += even.eq(t.hi)
        for k, branch in enumerate(h.branches):
            m.d.sync += branch.eq((-even if k & 2 else even) + (-t.hi if k & 1 else t.hi))
        m.d.sync += [h.iv.eq(t.hv & ~loss), h.frame.eq(t.hf), h.pos.eq(t.hp), h.i.eq(t.hi)]
        m.d.sync += [cfg.eq(h.cfg), cv.eq(h.cfg_valid & ~loss & ~h.fail)]
        m.d.comb += [
            front.i.eq(self.i), front.q.eq(self.q), front.iv.eq(self.iv & ~self.restart),
            self.accept.eq(front.ready & ~self.restart),
            a.iv.eq(front.ov), a.i.eq(front.oi), a.q.eq(front.oq), a.abort.eq(self.restart),
            t.iv.eq(a.ov), t.i.eq(a.oi), t.q.eq(a.oq), t.frame.eq(a.frame), t.pos.eq(a.pos),
            t.abort.eq(loss), h.abort.eq(loss),
            e.cfg.eq(cfg), e.cv.eq(cv & ~loss & ~h.fail), e.fail.eq(h.fail), e.loss.eq(loss),
            e.mv.eq(t.mv), e.w2.eq(t.mv & (t.mp==0) & (t.mf==0)),
            e.active.eq(s.active), e.gap.eq(s.gap),
            s.last_slot.eq(e.last_slot),
            s.cfg.eq(cfg), s.cfg_valid.eq(e.load), s.abort.eq(e.abort),
            s.iv.eq(e.take), s.i.eq(t.mi), s.q.eq(t.mq), s.ready.eq(self.ready),
            self.zv.eq(front.ov), self.zi.eq(front.oi), self.zq.eq(front.oq),
            self.av.eq(a.ov), self.ai.eq(a.oi), self.aq.eq(a.oq), self.ap.eq(a.pos), self.af.eq(a.frame),
            self.locked.eq(a.locked), self.lost.eq(a.lost),
            self.cfg.eq(cfg), self.cv.eq(e.cv), self.hfail.eq(h.fail), self.hcorr.eq(h.corrected),
            self.take.eq(e.take), self.armed.eq(e.armed), self.invalid.eq(e.invalid),
        ]
        for unit, keys in [(t, "hv hp hf hi mv mp mf mi mq"),
                           (s, "active gap ov o sop last tsid bad corrected level packets overruns failed")]:
            for name in keys.split():
                m.d.comb += getattr(self,name).eq(getattr(unit,name))
        for event, count in [(a.lost,self.losses), (h.fail,self.tmcc_errors), (e.invalid,self.rejected)]:
            with m.If(event):
                m.d.sync += count.eq(count+1)
        return m
