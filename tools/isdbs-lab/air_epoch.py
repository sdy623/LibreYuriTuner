"""Validate and lease a static ISDB-S slot table for exactly one following SF."""
from amaranth import Cat, Elaboratable, Module, Signal


class Epoch(Elaboratable):
    def __init__(self):
        self.cfg, self.cv, self.fail, self.loss = Signal(8), Signal(), Signal(), Signal()
        self.mv, self.w2, self.active, self.gap = Signal(), Signal(), Signal(), Signal()
        self.load, self.take, self.abort = Signal(), Signal(), Signal()
        self.running, self.armed, self.invalid = Signal(), Signal(), Signal()
        self.last_slot = Signal(range(48), init=47)

    def elaborate(self, platform):
        m = Module()
        # Same shift order as Service. As each new byte enters, compare it
        # with the byte leaving. On a change discard the entire in-flight epoch.
        word = Signal(384)
        n = Signal(range(48))
        discard = Signal()
        scan = Signal()
        slot = Signal(range(48))
        # Compute the 8 validity bits while the last TMCC byte is arriving.
        # Only referenced IDs are checked. Shift the next 3-bit selector to
        # the low end rather than driving a 48:1 mux into the global abort.
        incoming = Cat(self.cfg,word[:376])
        def field(start, length):
            return incoming[384-start-length:384-start]
        ids = [field(189 + 16*k, 16) for k in range(8)]
        selectors = Signal(144)
        bad_ids = Signal(8)
        unused = Signal(8)
        found = Signal()
        last = Signal(range(48))
        assigned = ~unused.bit_select(selectors[:3], 1)
        with m.If(self.cv & (n==47)):
            m.d.sync += found.eq(0)
            m.d.sync += selectors.eq(Cat(*(field(45+3*k,3) for k in range(48))))
            for i,ts in enumerate(ids):
                duplicate = Cat(*(ts == other for j,other in enumerate(ids) if j!=i)).any()
                # Unassigned slots may share FFFF. Real IDs must remain unique.
                m.d.sync += bad_ids[i].eq((ts != 0xffff) & duplicate)
                m.d.sync += unused[i].eq(ts == 0xffff)
        with m.Elif(scan):
            m.d.sync += selectors.eq(selectors >> 3)
            with m.If(assigned):
                m.d.sync += [last.eq(slot), found.eq(1)]
        # Different tables require a fresh coherent SF. No roll-over on a
        # missing TMCC, even if the previous Service is still draining TS.
        change = self.active & self.cv & (self.cfg != word[376:])
        empty = (slot == 47) & ~found & ~assigned
        invalid = scan & (~self.active | bad_ids.bit_select(selectors[:3],1) | empty)
        expired = self.w2 & self.running & ~self.armed
        m.d.comb += [
            self.invalid.eq(change | invalid | expired),
            self.abort.eq(self.loss | self.fail | self.invalid),
            self.load.eq(self.cv & ~self.active & ~self.abort & ~discard),
            self.take.eq(self.mv & self.active & ~self.abort &
                         ((self.w2 & self.armed) | (~self.w2 & self.running))),
        ]
        # gap includes Service's own FIFO overrun. Do not feed it back
        # combinationally into take/abort.
        # Only loss/fail also cancel Header. Other interruptions must eat
        # the rest of this verified burst, never use its tail as byte zero.
        with m.If(self.loss | self.fail | (self.cv & (n == 47))):
            m.d.sync += [n.eq(0), discard.eq(0)]
        with m.Else():
            with m.If(self.cv):
                m.d.sync += n.eq(n+1)
            with m.If((self.gap | self.abort) & ((n != 0) | self.cv)):
                m.d.sync += discard.eq(1)
        with m.If(self.gap | self.abort):
            m.d.sync += [scan.eq(0), self.armed.eq(0), self.running.eq(0)]
        with m.Else():
            with m.If(self.cv & ~discard):
                m.d.sync += word.eq(Cat(self.cfg,word[:376]))
                with m.If(n == 47):
                    m.d.sync += [scan.eq(1), slot.eq(0)]
            with m.If(scan):
                with m.If(slot == 47):
                    # Commit atomically: the previous SF may still be draining.
                    with m.If(assigned):
                        m.d.sync += self.last_slot.eq(47)
                    with m.Else():
                        m.d.sync += self.last_slot.eq(last)
                    m.d.sync += [scan.eq(0), self.armed.eq(1)]
                with m.Else():
                    m.d.sync += slot.eq(slot+1)
            with m.If(self.w2):
                m.d.sync += [self.running.eq(self.armed & self.active), self.armed.eq(0)]
        return m
