"""Cycle-exact fixed-parameter SymbolsRx with a precomputed feedback queue.

The current IQTop supplies constant loop registers for the entire START epoch.
Keep that contract: changing loop parameters requires START. No global monkey
patch and no change to the pinned upstream file. The generated implementation
can be saved with transformed_source() for inspection.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / 'fpga/reference/isdb_fpga/frontend.py'


def transformed_source():
    source = SOURCE.read_text()
    old_doc = ('The loop update itself (model\n'
               'step 3.2) is combinational at D0: v + ki*e, its saturation, the period and\n'
               'the AGC sum, one add-and-clamp chain each (within one 62.5 MHz cycle).')
    assert source.count(old_doc) == 1
    source = source.replace(old_doc,
        'This candidate precomputes model step 3.2 before queueing: integral/AGC\n'
        'recurrence at D15, period addition at D16, period clamp/store at D17.\n'
        'D0 consumes the result at the same symbol k+24. Parameters are stable\n'
        'between START pulses, as in IQTop. Output cycles and values are unchanged.')
    first = source.index('        # ---- error queue (model step 3.6)')
    last = source.index('        # ---- decision at D0', first)
    source = source[:first] + '''        # Precompute the same serial integrator recurrence when a term is
        # produced at D15. It is consumed, unchanged, at symbol k+24.
        # The queue is ready by D18 even for one symbol on every clock.
        qbits = 6
        qmem = Memory(shape=unsigned(32 + GAIN_ACC_BITS), depth=1 << qbits, init=[])
        m.submodules.errq = qmem
        q_rp = qmem.read_port(domain="comb")
        q_wp = qmem.write_port()
        q_rd, q_wr = Signal(qbits), Signal(qbits)
        m.d.comb += q_rp.addr.eq(q_rd)
        new_p = q_rp.data[:32]
        new_g = q_rp.data[32:]
        calc_v = Signal(signed(40), attrs=NO_DSP)
        calc_g = Signal(GAIN_ACC_BITS)
        calc_valid1, calc_valid2 = Signal(), Signal()
        calc_pbase = Signal(signed(42), attrs=NO_DSP)
        calc_psum = Signal(signed(42), attrs=NO_DSP)
        calc_g2 = Signal(GAIN_ACC_BITS)
        vmax = Signal(signed(40))
        m.d.comb += vmax.eq(r.integrator_max << KI_FRAC)

''' + source[last:]
    old = 'v.eq(new_v), period.eq(new_p), gain_acc.eq(new_g), q_rd.eq(q_rd + 1)'
    assert source.count(old) == 1
    source = source.replace(old, 'period.eq(new_p), gain_acc.eq(new_g), q_rd.eq(q_rd + 1)')
    first = source.index('        m.d.comb += [\n            q_wp.addr.eq(q_wr)')
    last = source.index('        # ---- per-symbol internals', first)
    source = source[:first] + '''        # Stage A: update independent ordered recurrence; split period's
        # two additions across stages without changing its signed42 wrap.
        cvsum = Signal(signed(41), attrs=NO_DSP)
        cgsum = Signal(signed(34), attrs=NO_DSP)
        m.d.comb += [cvsum.eq(calc_v + kie2), cgsum.eq(calc_g + ags2)]
        m.d.sync += [calc_valid1.eq(at(LAST)), calc_valid2.eq(calc_valid1)]
        with m.If(at(LAST)):
            m.d.sync += [calc_v.eq(sat(cvsum, -vmax, vmax)),
                         calc_g.eq(sat(cgsum, 0, (1 << GAIN_ACC_BITS) - 1)),
                         calc_pbase.eq(r.period_nominal + kpe2)]
        # Stage B: only one adder; use A's newly accumulated v/g.
        with m.If(calc_valid1):
            m.d.sync += [calc_psum.eq(calc_pbase + (calc_v >> KI_FRAC)),
                         calc_g2.eq(calc_g)]
        # Stage C: clamp and store. No integration/clamping remains at D0.
        m.d.comb += [q_wp.addr.eq(q_wr),
            q_wp.data.eq(Cat(sat(calc_psum, r.period_min, r.period_max)[:32], calc_g2)),
            q_wp.en.eq(calc_valid2)]
        with m.If(calc_valid2):
            m.d.sync += q_wr.eq(q_wr + 1)
        with m.If(self.start):
            m.d.sync += [calc_v.eq(0), calc_g.eq(r.agc_init),
                         calc_valid1.eq(0), calc_valid2.eq(0)]

''' + source[last:]
    return source


_scope = {'__name__': __name__, '__file__': str(SOURCE)}
exec(compile(transformed_source(), str(SOURCE), 'exec'), _scope)
SymbolFrontend = _scope['SymbolFrontend']
