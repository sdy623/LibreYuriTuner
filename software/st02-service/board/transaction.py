"""DFX-1 Fit-01 PS transaction. Inject a single-owner MMIO bus and manager.
No discovery, hardware loader, RF tuning, filesystem writes or boot takeover.
"""
from hashlib import sha256
from pathlib import Path
import threading
import time
from types import MappingProxyType

from verify_bits import MODES, SHELL

MODE, STATUS, ID = 0x400, 0x404, 0x408
RUN, HEAD, TAIL, LEVEL, BASE, DMA = 0x10, 0x48, 0x4c, 0x5c, 0x200, 0x204
FULL = "s_full.bit.bin"
RATE = {"s": 40000000, "t": 8126983, "loop": 0}
PARTIAL = {m: m + "_partial.bit.bin" for m in MODES}


class Stop(RuntimeError):
    """No new load until the caller diagnoses and re-establishes the session."""


def expect(ok, why):
    if not ok:
        raise Stop(why)


class Images:
    """The trusted build record must come from outside the transport directory."""

    def __init__(self, directory, record):
        expect(record["shell"] == SHELL, "wrong shell")
        files = record["images"]
        expect(set(files) == {FULL, *PARTIAL.values()}, "unexpected image set")
        data = {}
        for name, spec in files.items():
            path = Path(directory) / name
            size = 4243328 if name == FULL else 3837728
            expect(not path.is_symlink() and path.is_file() and path.stat().st_size == size,
                   "wrong image size: " + name)
            raw = path.read_bytes()
            expect(len(raw) == size == spec["bytes"] and sha256(raw).hexdigest() == spec["sha256"],
                   "firmware integrity: " + name)
            data[name] = raw  # load these same bytes; never reopen by user-supplied name
        self.full_id = files[FULL]["sha256"]
        self.partials = MappingProxyType({k: data[v] for k, v in PARTIAL.items()})


class Switch:
    """One instance for a continuous, exclusive, already-established full S session.

    Platform must attest the exact full image and ownership *before* MMIO. A
    timeout/indeterminate write poisons this instance. No blind partial retry.
    """

    def __init__(self, bus, manager, images, *, resume=None):
        self.bus, self.port, self.images = bus, manager, images
        self.lock = threading.Lock()
        self.events = []
        self.fault = None
        self.mode = None
        self.owner = None
        self._preflight()
        if resume is None:
            self._release("s")
        else:
            # A current-boot receipt is necessary, never infer session ownership
            # from a mode value. Only a completely detached RM may reattach.
            r = self.bus.read
            expect(resume in MODES and r(STATUS) == 4 | MODES[resume] and
                   not any(r(a) for a in (BASE, DMA, RUN, HEAD, TAIL, LEVEL, 0x304))
                   and self._matches(resume), "cannot resume detached RM")
            self.mode = resume
            self.events.append(("resumed", resume))

    def _preflight(self):
        self.port.require_session(self.images.full_id)
        expect(self.port.state() == "operating" and self.port.flags() == 0, "manager unavailable")
        r = self.bus.read
        expect(r(ID) == 0x44465831 and r(0x420) == 0x54534632 and
               r(0) == 0x49534442 and r(4) == 0x10000, "DFX1 TSF2 ABI")

    def _isolated(self):
        r = self.bus.read
        expect(r(MODE) == 0 and r(STATUS) & 4 and
               not any(r(a) for a in (RUN, DMA, HEAD, TAIL, LEVEL, BASE, 0x14, 0x40, 0x304, 0x40c, 0x424)),
               "isolation not confirmed")

    def _release(self, target):
        self._preflight()
        self._isolated()
        r, kind = self.bus.read, MODES[target]
        expect(all(r(STATUS) == (4 | kind) for _ in range(3)), "unexpected or unstable RM")
        self.bus.write(MODE, kind)
        if not self._matches(target):
            if r(STATUS) & 4:
                self.bus.write(MODE, 0)
                self._isolated()
            raise Stop("RM capability readback")
        self.mode = target
        self.events.append(("idle", target))

    def _matches(self, target):
        r = self.bus.read
        return (r(MODE) == r(8) == MODES[target] and r(12) == RATE[target] and r(RUN) == 0 and
                r(0x40) == {"s": 0x54535232, "t": 0x54535432, "loop": 0}[target] and
                r(0x424) == (0x01000000 if target == "t" else 0) and
                (target != "t" or not r(0x428)) and
                r(0x300) == (0x53594d31 if target == "s" else 0))

    def bind_s(self, rx):
        """Register the actual pinned buffer owner before starting S reception."""
        with self.lock:
            expect(not self.fault and self.mode == "s" and self.owner is None and
                   rx._mmio is self.bus, "wrong DDR owner")
            rx._bound()
            self.owner = rx

    def start_diagnostic(self):
        """Declare IQ usable only after the ADC-domain acknowledgement."""
        with self.lock:
            expect(not self.fault and self.mode in ("loop", "t"), "not a diagnostic RM")
            self._preflight()
            r = self.bus.read
            kind = MODES[self.mode]
            expect(r(MODE) == kind and r(STATUS) == (4 | kind) and not r(RUN), "not idle")
            return self._start()

    def _start(self):
        r = self.bus.read
        self.bus.write(RUN, 1)
        deadline = time.monotonic() + 2
        while not r(0x14) & 1:
            if time.monotonic() >= deadline:
                self.bus.write(RUN, 0)
                raise Stop("ADC did not come online")
        return r(0x60)

    def _tmcc(self, advance):
        """Probe a fresh T frame using an externally bounded sample window.

        advance only supplies IQ/time, not an acceptance verdict. No RF writes.
        On success leave T running, with that snapshot available to the owner.
        """
        b = self.bus
        epoch = self._start()
        old = b.read(0x1c)
        b.write(0x18, 1)
        try:
            advance()
        except BaseException:
            # A broken observer is not a negative signal measurement. Stop
            # only our own T epoch, isolate, and do not issue a second load.
            self._preflight()
            if b.read(MODE) == 2 and b.read(0x60) == epoch:
                self._drain()
            raise
        self._preflight()
        expect(b.read(MODE) == 2 and (b.read(STATUS) & 3) == 2 and
               b.read(0x60) == epoch and b.read(RUN) == 1, "lost T session")
        flags = b.read(0x14)
        fresh = (flags & 0x1d) == 9 and b.read(0x1c) == ((old + 1) & 0xffffffff)
        usable = fresh and b.read(0x41c) == 0 and b.read(0x40c) > 0
        self.events.append(("tmcc_ready" if usable else "tmcc_missing_or_fault", epoch))
        return usable

    def isolate(self):
        with self.lock:
            expect(not self.fault and self.mode, "session blocked")
            self._preflight()
            expect(self.bus.read(MODE) == MODES[self.mode], "mode changed")
            self._drain()

    def _drain(self):
        r, w = self.bus.read, self.bus.write
        if self.owner is not None:
            self.owner._bound()
        else:
            expect(not any(r(a) for a in (BASE, DMA, HEAD, TAIL, LEVEL)), "unowned queue")
        # DmaReceiver.stop() alone disables DMA first. Stop production instead,
        # while the writer can still publish every committed FIFO record.
        w(RUN, 0)
        end = time.monotonic() + 2
        n = 0
        while True:
            expect(not r(DMA) & 4, "DMA fault: keep pin")
            if self.owner is not None:
                n += len(self.owner.read(2048).packets)
            if not (r(RUN) or r(LEVEL) or r(DMA) & 2 or r(HEAD) != r(TAIL)):
                break
            expect(time.monotonic() < end, "drain timed out: keep pin")
        # No clear or unpin until both queues and the AXI writer are empty.
        if self.owner is not None:
            expect(not r(DMA) & 4, "DMA error at drain")
            self.owner.close()
            self.owner = None
        self.events.append(("drained", n))
        while not r(STATUS) & 4:
            expect(time.monotonic() < end, "no stop acknowledgement")
        w(MODE, 0)
        self._isolated()
        self.mode = None
        self.events.append(("isolated", 0))

    def _replace(self, target):
        self._preflight()
        self._isolated()
        port = self.port
        try:
            port.set_flags(1)
            expect(port.flags() == 1, "partial flag not latched")
            self._isolated()
            self.events.append(("request", target))
            # Synchronous completion is mandatory. Exceptions are NOT retries.
            port.program(PARTIAL[target], self.images.partials[target])
            expect(port.flags() == 1 and port.state() == "operating", "load incomplete")
        finally:
            port.set_flags(0)
        self._release(target)

    def switch(self, target, *, tmcc_window=None):
        """Return reused, ready (idle), tmcc (running) or rolled_back (idle).
        With a T probe, missing TMCC requests the previous RM. Transfer errors
        and wrong identities are never treated as mere signal failures.
        """
        if target not in MODES:
            raise ValueError("only s, t, loop")
        if tmcc_window is not None and (target != "t" or not callable(tmcc_window)):
            raise ValueError("T probe requires a bounded sample window")
        if not self.lock.acquire(blocking=False):
            raise Stop("switch in progress")
        try:
            expect(self.fault is None and self.mode, "session blocked")
            old = self.mode
            self._preflight()
            r = self.bus.read
            expect(r(MODE) == MODES[old] and r(STATUS) & 3 == MODES[old] and
                   not r(DMA) & 4, "active mode or DMA fault")
            if old == target:
                return "reused"
            self._drain()
            self._replace(target)
            if tmcc_window is None:
                return "ready"
            if self._tmcc(tmcc_window):
                return "tmcc"
            self.events.append(("rejected", target))
            self._drain()
            self._replace(old)
            self.events.append(("rolled_back", old))
            return "rolled_back"
        except BaseException as exc:
            self.fault = self.fault or str(exc) or type(exc).__name__
            raise
        finally:
            self.lock.release()
