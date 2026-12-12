"""Continuous ADC -> paced decoder crossing, with a drain/ack loss barrier.

Domains are supplied by the caller: adc (source) and sync (decoder). Reset
both from the same global reset, synchronously released per domain. Use
discontinuity for runtime cuts, never reset just one domain.
"""
from amaranth import Cat, ClockDomain, ClockSignal, Elaboratable, Module, ResetSignal, Signal, signed
from amaranth.hdl import Fragment
from amaranth.lib.cdc import FFSynchronizer
from amaranth.lib.fifo import AsyncFIFOBuffered


class _CdcAttributes:
    """Keep synchronizer intent in generic RTL; board Tcl must constrain CDC.

    Mirrors Amaranth's generic synchronizers, with ASYNC_REG/SHREG_EXTRACT
    attached to their stages. The pinned 0.5.10 API is checked by simulation.
    """
    def get_ff_sync(self, sync):
        m=Module()
        stages=[Signal(sync.i.shape(),name=f"stage{k}",init=sync._init,
                       reset_less=sync._reset_less,
                       attrs={"ASYNC_REG":"TRUE","SHREG_EXTRACT":"NO"})
                for k in range(sync._stages)]
        for a,b in zip((sync.i,*stages),stages):m.d[sync._o_domain] += b.eq(a)
        m.d.comb += sync.o.eq(stages[-1])
        return m

    def get_async_ff_sync(self, sync):
        m=Module();m.domains += ClockDomain("async_ff",async_reset=True,local=True)
        stages=[Signal(name=f"stage{k}",init=1,
                       attrs={"ASYNC_REG":"TRUE","SHREG_EXTRACT":"NO"})
                for k in range(sync._stages)]
        for a,b in zip((0,*stages),stages):m.d.async_ff += b.eq(a)
        m.d.comb += [ResetSignal("async_ff").eq(sync.i if sync._edge=="pos" else ~sync.i),
                     ClockSignal("async_ff").eq(ClockSignal(sync._o_domain)),sync.o.eq(stages[-1])]
        return m


class AdcCdc(Elaboratable):
    def __init__(self, depth=1025, catchup_threshold=16):
        if depth < 9 or (depth-1) & (depth-2):
            raise ValueError("depth must be a power of two plus one, >=9")
        if not 4 <= catchup_threshold < depth-1:
            raise ValueError("catch-up watermark must be >=4 and below depth-1")
        self.depth, self.catchup_threshold = depth, catchup_threshold
        # adc domain: online is status only, not source flow control.
        self.iv, self.discontinuity, self.expected = Signal(), Signal(), Signal()
        self.i, self.q = Signal(signed(16)), Signal(signed(16))
        self.online = Signal()
        self.written, self.drop = Signal(), Signal()
        self.adc_received, self.adc_dropped = Signal(32), Signal(32)
        self.adc_overruns, self.adc_events, self.adc_missing = Signal(32), Signal(32), Signal(32)
        # sync domain. ov means a transfer, and is always gated by accept.
        self.accept = Signal()
        self.ov, self.oi, self.oq = Signal(), Signal(signed(16)), Signal(signed(16))
        self.restart, self.flushing, self.live, self.drain = Signal(), Signal(), Signal(), Signal()
        self.level = Signal(range(depth+1))
        self.peak = Signal(range(depth+1))
        self.delivered, self.discarded, self.restarts, self.catchups = (Signal(32) for _ in range(4))
        # Registered Gray-counter snapshots; settle after ADC stops before
        # treating received == delivered + discarded + dropped as an audit.
        self.received, self.dropped, self.overruns, self.events = (Signal(32) for _ in range(4))
        self.missing = Signal(32)
        self.losses = Signal(32)

    def elaborate(self, platform):
        m = Module()
        m.submodules.fifo = fifo = AsyncFIFOBuffered(width=32, depth=self.depth,
            exact_depth=True, w_domain="adc", r_domain="sync")
        request, request_r, acknowledged, acknowledged_w = (Signal() for _ in range(4))
        started, started_w, online_r = Signal(), Signal(), Signal()
        for name, src, dst, domain in [
            ("request",request,request_r,"sync"), ("ack",acknowledged,acknowledged_w,"adc"),
            ("start",started,started_w,"adc"), ("online",self.online,online_r,"sync")]:
            m.submodules[name+"_cdc"] = FFSynchronizer(src,dst,o_domain=domain,reset_less=False)
        startup = Signal(range(7))
        with m.If(fifo.r_rst):
            m.d.sync += [startup.eq(0),started.eq(0)]
        with m.Elif(~started):
            with m.If(startup == 6):
                m.d.sync += started.eq(1)
            with m.Else():
                m.d.sync += startup.eq(startup+1)

        pending = request != acknowledged_w
        missing_now = self.expected & ~self.iv
        hole_active = Signal()
        m.d.adc += hole_active.eq(missing_now)
        event = self.discontinuity | (missing_now & ~hole_active)
        overflow = self.online & self.iv & ~fifo.w_rdy & ~self.discontinuity
        cut = self.online & (event | overflow)
        write = self.iv & self.online & ~self.discontinuity & fifo.w_rdy
        m.d.comb += [self.online.eq(started_w & ~pending),
                     fifo.w_en.eq(write), fifo.w_data.eq(Cat(self.i,self.q)),
                     self.written.eq(write), self.drop.eq(self.iv & ~write)]
        with m.If(cut):
            m.d.adc += request.eq(~request)
        increments = [(self.adc_received,self.received,self.iv),
                      (self.adc_dropped,self.dropped,self.drop),
                      (self.adc_overruns,self.overruns,overflow),
                      (self.adc_events,self.events,event),
                      (self.adc_missing,self.missing,missing_now)]
        for idx,(counter,out,enable) in enumerate(increments):
            nxt, gray, sampled = Signal(32), Signal(32), Signal(32)
            m.d.comb += nxt.eq(counter + enable)
            m.d.adc += [counter.eq(nxt),gray.eq(nxt ^ (nxt>>1))]
            m.submodules[f"count{idx}_cdc"] = FFSynchronizer(gray,sampled,reset_less=False)
            for bit in range(32):
                m.d.comb += out[bit].eq(sampled[bit:].xor())

        RUN, SETTLE, DRAIN = range(3)
        state = Signal(range(3))
        seen = Signal()
        wait = Signal(range(5))
        empty = Signal(range(3))
        run_length = Signal(range(3))
        new_request = request_r != seen
        pace = (run_length == 0) | ((run_length == 1) & (fifo.r_level >= self.catchup_threshold))
        deliver = (state == RUN) & ~new_request & started & ~fifo.r_rst & fifo.r_rdy & self.accept & pace
        discard = (state == DRAIN) & fifo.r_rdy
        m.d.comb += [self.restart.eq(new_request), self.flushing.eq((state != RUN) | new_request),
                     self.live.eq(started & online_r & ~self.flushing),
                     fifo.r_en.eq(deliver | discard), self.ov.eq(deliver),self.drain.eq(discard),
                     self.oi.eq(fifo.r_data[:16]),self.oq.eq(fifo.r_data[16:]),
                     self.level.eq(fifo.r_level), self.losses.eq(self.dropped+self.discarded)]
        with m.If(fifo.r_level > self.peak):
            m.d.sync += self.peak.eq(fifo.r_level)
        with m.If(deliver):
            m.d.sync += [self.delivered.eq(self.delivered+1),run_length.eq(run_length+1)]
            with m.If(run_length != 0):
                m.d.sync += self.catchups.eq(self.catchups+1)
        with m.Else():
            m.d.sync += run_length.eq(0)
        with m.If(discard):
            m.d.sync += self.discarded.eq(self.discarded+1)
        with m.If(new_request):
            # Stop all delivery before propagating this synchronous restart.
            # The extra settling cycles let the final write pointer arrive.
            m.d.sync += [seen.eq(request_r),state.eq(SETTLE),wait.eq(4),empty.eq(0),
                         self.restarts.eq(self.restarts+1)]
        with m.Elif(state == SETTLE):
            with m.If(wait == 1):
                m.d.sync += state.eq(DRAIN)
            with m.Else():
                m.d.sync += wait.eq(wait-1)
        with m.Elif(state == DRAIN):
            with m.If(fifo.r_rdy):
                m.d.sync += empty.eq(0)
            with m.Elif(empty == 2):
                m.d.sync += [acknowledged.eq(seen),state.eq(RUN)]
            with m.Else():
                m.d.sync += empty.eq(empty+1)
        return Fragment.get(m,_CdcAttributes()) if platform is None else m
