"""LibreSDR receive IP boundary (not a board top). Both resets are mandatory."""
from amaranth import Elaboratable, Module, Signal
from adc_cdc import AdcCdc
from ts_axis import TsAxis


class Radio(Elaboratable):
    def __init__(self, air, *, output_stage=False):
        self.output_stage = output_stage
        self.adc, self.air, self.axis = AdcCdc(), air, TsAxis()
        for unit, prefix, names in (
            (self.adc, "adc_", "iv i q online expected missing discontinuity received dropped discarded events overruns losses delivered restarts catchups peak"),
            (self.air, "rx_", "locked losses tmcc_errors rejected overruns failed packets level"),
            (self.axis, "", "tvalid tready tlast tkeep tdata tuser"),
            (self.axis, "ts_", "packets_in packets_out dropped_bytes dropped_packets protocol_errors gaps input_stalls output_stalls level"),
        ):
            for name in names.split():
                setattr(self, prefix+name, getattr(unit,name))
        self.rx_peak = Signal(12)

    def elaborate(self, platform):
        m = Module()
        m.submodules.ingress = a = self.adc
        m.submodules.receiver = r = self.air
        m.submodules.egress = t = self.axis
        m.d.comb += [
            a.accept.eq(r.accept), r.restart.eq(a.restart),
            r.iv.eq(a.ov), r.i.eq(a.oi), r.q.eq(a.oq),
        ]
        payload = [t.i.eq(r.o), t.sop.eq(r.sop), t.last.eq(r.last), t.tsid.eq(r.tsid),
                   t.bad.eq(r.bad), t.corrected.eq(r.corrected), t.gap.eq(r.gap)]
        if self.output_stage:
            # Reserve the next beat only while the assembler has capacity.
            # Only a packet commit can fill it on this edge. Leave a bubble
            # then, so no accepted byte can be stranded across a gap.
            commit = t.iv & (t.partial == 187)
            m.d.comb += r.ready.eq(t.ir & ~commit)
            m.d.sync += [t.iv.eq(r.ov & r.ready & ~r.gap), *payload]
        else:
            m.d.comb += [t.iv.eq(r.ov), r.ready.eq(t.ir), *payload]
        with m.If(r.level > self.rx_peak):
            m.d.sync += self.rx_peak.eq(r.level)
        return m
