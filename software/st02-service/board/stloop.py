"""Private B2b binding for the C++ receiver. No socket or command shell."""
import math
import os
from pathlib import Path
import re
import select
import signal
import socket
import stat
import struct
import sys
import time
from xml.etree import ElementTree


FRAME = struct.Struct("<cI")
MASK = 0xffffffff
CAPACITY, WORDS, BATCH = 32768, 49, 2048
HWH = Path("/opt/libreyuridtv/b2/system.hwh")
FIRST_PICTURE = Path(__file__).resolve().parents[2] / "first-picture"


class LostPeer(Exception):
    """A partial output frame is not recoverable. Do not write another frame."""


class Frames:
    def __init__(self, fd):
        self.fd = fd
        os.set_blocking(fd, False)

    def __call__(self, kind, data=b""):
        # Even at full mux rate the DDR ring holds ~0.94 s. Never block forever
        # on the daemon, and never advance the hardware tail for a partial frame.
        view = memoryview(FRAME.pack(kind, len(data)) + data)
        until = time.monotonic() + 0.5
        try:
            while view:
                left = until - time.monotonic()
                if left <= 0:
                    raise LostPeer("stalled worker pipe")
                try:
                    n = os.write(self.fd, view)
                except BlockingIOError:
                    select.select([], [self.fd], [], left)
                    continue
                if not n:
                    raise LostPeer("closed worker pipe")
                view = view[n:]
        except OSError as exc:
            raise LostPeer(str(exc)) from exc


def require_cfo(path):
    param = ElementTree.parse(path).findall(
        ".//MODULE[@INSTANCE='isdb_pynq_0']/PARAMETERS/PARAMETER[@NAME='ENABLE_AUTO_CFO']")
    if [p.get("VALUE") for p in param] != ["1"]:
        raise RuntimeError("B2b auto-CFO HWH required")


def hardware():
    # Defer every hardware import until the first explicit TUNE. The privileged
    # worker uses the frozen bindings, not code from a writable Notebook tree.
    if not sys.flags.isolated or socket.gethostname() != "libresdr-yuri":
        raise RuntimeError("requires isolated Python on Yuri")
    if Path("/sys/class/fpga_manager/fpga0/state").read_text().strip() != "operating":
        raise RuntimeError("static PL not operating")
    require_cfo(HWH)
    for subdir, files in (("ps", ["isdb_pynq", "isdb_dma"]),
                          ("tuner", ["board", "receiver", "rf", "psi", "long_record"])):
        path = FIRST_PICTURE / subdir
        if not all((path / (name + ".py")).is_file() for name in files):
            raise RuntimeError("missing frozen first-picture bindings")
        sys.path.insert(0, str(path))
    from board import Board
    from isdb_dma import DEBUG_FIELDS
    from long_record import quiet
    quiet()
    return Board(HWH, confirmed=True), DEBUG_FIELDS


def measurement(radio, path):
    """Forward the driver's magnitude in dB. Never infer C/N or MER."""
    try:
        raw = radio.io.read(path).split()
        value = float(raw[0])
        if math.isfinite(value) and raw[1:] in ([], ["dB"]):
            return str(value)
    except (OSError, ValueError, IndexError):
        pass
    return "nan"


class SymbolBank:
    """Only for the paired SYM1 image. Slice reads between DDR drains."""
    def __init__(self, rx):
        self.rx = rx
        if rx._read(0x300) != 0x53594d31:
            raise RuntimeError("SYM1 monitor image required")
        self.cancel()

    def cancel(self):
        self.rx._mmio.write(0x304, 2)
        self.words = None

    def arm(self, epoch):
        self.cancel()
        self.epoch = epoch
        self.words = []
        self.rx._mmio.write(0x304, 1)

    def step(self):
        if self.words is None:
            return None
        rx = self.rx
        state = rx._read(0x304)
        if state == 1:
            return None
        if state != 2 or rx._read(0x314) != self.epoch:
            self.cancel()
            return None
        start = len(self.words)
        for i in range(start, start + 64):
            rx._mmio.write(0x308, i)
            self.words.append(rx._read(0x30c))
            if i == 0:
                self.first = rx._read(0x310)
        if len(self.words) < 1024:
            return None
        last = rx._read(0x310)
        result = None
        if (rx._read(0x304) == 2 and rx._read(0x314) == self.epoch
                and rx._read(0x60) == self.epoch and rx._read(0x14) & 3 == 3):
            result = struct.pack("<1027I", self.epoch, self.first, last, *self.words)
        self.cancel()
        return result


class Hardware:
    def __init__(self, emit, factory=hardware):
        self.emit, self.factory = emit, factory
        self.board = self.frequency = None
        self.running = False
        self.prefix = None
        self.symbols = None

    @staticmethod
    def rf_key(actual):
        # Instantaneous gain is not part of an AGC configuration.
        return tuple(actual[k] for k in ("if_hz", "rf_port", "sample_rate_hz",
                     "adc_sample_rate_hz", "bandwidth_hz", "gain_mode")) + (
                     actual["gain_db"] if actual["gain_mode"] == "manual" else None,)

    def switch(self, hz, tsid, epoch):
        """Return None to perform a normal stop/tune. Never reuse a scan."""
        if not self.running or not tsid or not self.tsid or hz != self.frequency:
            return None
        rx, radio = self.board.rx, self.board.radio
        radio._idle()
        actual = radio._readback()
        if self.rf_key(actual) != self.rf:
            self.frequency = None  # force full RF configuration on fallback
            return None
        with rx._guard:
            rx._check_consumer(rx._epoch, rx._tail)
            snap = rx.debug_snapshot()
            if (snap["flags"] & 3 != 3 or snap["epoch"] != epoch or
                    rx._read(0x204) & 5 != 1 or rx._read(0x6c) != (0x10000 | self.tsid)):
                return None
            if self.symbols:
                self.symbols.cancel()
            if tsid == self.tsid:
                # Same tag: forward the already committed prefix before H so
                # the daemon still classifies it as old, including stale PSI.
                # Snapshot once, not a potentially infinite "drain until empty".
                pending = (rx._read(0x48) - rx._tail) & MASK
                while pending > 0:
                    before = rx._tail
                    if not self.step():
                        raise RuntimeError("committed prefix disappeared")
                    pending -= (rx._tail - before) & MASK
            else:
                rx.select_tsid(tsid)
                if rx._read(0x6c) != (0x10000 | tsid):
                    raise RuntimeError("live TS filter readback mismatch")
                # Already committed records keep the old tag. Only a contiguous
                # prefix may cross this boundary; the daemon accounts for it.
                self.prefix, self.tsid = self.tsid, tsid
        return actual["if_hz"]

    def tune(self, hz, tsid):
        if self.board is None:
            import numpy
            self.np = numpy
            self.board, self.fields = self.factory()
            self.board.__enter__()
        rx, radio = self.board.rx, self.board.radio
        # The previous run has stopped and its committed DDR tail was drained.
        rx.clear_queue()
        if self.frequency != hz:
            actual = radio.tune(hz)
        else:
            radio._idle()
            actual = radio._readback()
        if (abs(actual["if_hz"] - hz) > 100 or actual["sample_rate_hz"] != 40_000_000
                or actual["adc_sample_rate_hz"] not in (None, 40_000_000)
                or actual["bandwidth_hz"] != radio.bandwidth_hz
                or actual["gain_mode"] != radio.gain_mode):
            raise RuntimeError("B2 RF readback mismatch")
        self.frequency = hz
        self.rf = self.rf_key(actual)
        self.prefix = None
        self.tsid = tsid
        rx.select_tsid(tsid or None)
        if rx.status()["ts_filter"] != (0x10000 | tsid if tsid else 0):
            raise RuntimeError("B2 TS filter readback mismatch")
        if "--symbols" in sys.argv[1:] and self.symbols is None:
            self.symbols = SymbolBank(rx)
        rx.start()
        self.running = True
        return actual["if_hz"]

    def status(self, snap=None):
        observe = snap is None and self.symbols is not None and self.tsid
        if snap is None:
            snap = self.board.rx.debug_snapshot()
        radio = self.board.radio
        values = [str(snap[field]) for field in self.fields]
        values += [measurement(radio, radio.phy / "in_voltage0_rssi"),
                   measurement(radio, radio.paths["gain_db"])]
        self.emit(b"S", " ".join(values).encode("ascii"))
        if observe:
            if snap["flags"] & 3 == 3:
                self.symbols.arm(snap["epoch"])
            else:
                self.symbols.cancel()
        return (snap["flags"] & 3) == 3

    def step(self):
        if self.symbols:
            frame = self.symbols.step()
            if frame:
                self.emit(b"Y", frame)
        # Adapt the long_record.MuxWriter ownership contract to both filtered
        # and unfiltered TSR2. The daemon needs every tag, including scan IDs.
        rx, np = self.board.rx, self.np
        with rx._guard:
            epoch, tail = rx._epoch, rx._tail
            rx._check_consumer(epoch, tail)
            if rx._read(0x204) & 4:
                raise RuntimeError("DMA fault")
            available = (rx._read(0x48) - tail) & MASK
            if available > CAPACITY:
                raise RuntimeError("invalid DDR occupancy")
            if not available:
                return False
            slot = tail % CAPACITY
            count = min(BATCH, available, CAPACITY - slot)
            view = rx._buffer[slot * WORDS:(slot + count) * WORDS]
            view.invalidate()
            raw = memoryview(view).cast("B").tobytes()
            words = np.frombuffer(raw, "<u4").reshape(count, WORDS)
            tags = words[:, 47]
            ids = tags & 65535
            if self.prefix is not None:
                current = np.flatnonzero(ids != self.prefix)
                if current.size:
                    ids = ids[current[0]:]
                    self.prefix = None
                else:
                    ids = ids[:0]
            if (np.any((words[:, 0] & 255) != 0x47) or np.any(tags & 0xff800000)
                    or (self.tsid and np.any(ids != self.tsid))):
                raise RuntimeError("invalid TSR2 record or wrong TS_ID")
            rx._check_consumer(epoch, tail)
            self.emit(b"D", raw)
            rx._check_consumer(epoch, tail)
            new_tail = (tail + count) & MASK
            rx._mmio.write(0x4c, new_tail)
            rx._check_consumer(epoch, new_tail)
            rx._tail = new_tail
            return True

    def stop(self):
        if not self.running:
            return
        if self.symbols:
            self.symbols.cancel()
        rx = self.board.rx
        # A plain DmaReceiver.stop() disables the writer first. Stop the RX
        # producer first instead, so already committed FIFO records still
        # reach DDR. In B2 core_reset aborts only an incomplete input packet.
        with rx._guard:
            rx._check_consumer(rx._epoch, rx._tail)
            final = rx.debug_snapshot()  # core counters reset on RX stop
            rx._mmio.write(0x10, 0)
            if rx._read(0x10) & 1:
                raise RuntimeError("RX did not stop")
        self.status(final)
        until = time.monotonic() + 5
        while rx._read(0x5c) or rx._read(0x204) & 2:
            if time.monotonic() >= until:
                raise TimeoutError("FIFO did not drain")
            if not self.step():
                time.sleep(0.0001)
        rx.stop()
        self.running = False
        while self.step():
            if time.monotonic() >= until:
                raise TimeoutError("DDR did not drain")
        # Only now are these eight FIFO/DDR registers stationary. The core
        # counters in the pre-stop S frame must never be replaced with zeros.
        rx._check_consumer(rx._epoch, rx._tail)
        fifo = [rx._read(a) for a in (0x48, 0x4c, 0x50, 0x54, 0x58, 0x5c, 0x64, 0x68)]
        head, tail, _, _, _, level, accepted, _ = fifo
        if not head == tail == accepted or level or rx._read(0x204) & 7:
            raise RuntimeError("FIFO / DDR not drained")
        self.emit(b"F", " ".join(map(str, fifo)).encode("ascii"))

    def close(self):
        if self.board is None:
            return
        while True:
            try:
                self.board.close()  # retains allocation on busy; verifies RF restore
                break
            except Exception as exc:
                # Never abandon a pinned DMA target, even on parent death.
                try:
                    print("B2_HELD: retrying close:", exc, file=sys.stderr, flush=True)
                except OSError:
                    pass
                time.sleep(3)
        self.board = self.frequency = None
        self.running = False

        self.symbols = None


def serve(backend, emit, stopped, command_fd=0):
    """Cold A follows drain. Hot H can precede a tagged old-TS FIFO prefix."""
    buf = bytearray()
    next_status = 0
    wait = 0.1
    failed = True
    try:
        while not stopped():
            if b"\n" not in buf and select.select([command_fd], [], [], wait)[0]:
                block = os.read(command_fd, 256)
                if not block:
                    break
                buf.extend(block)
            if b"\n" in buf:
                line, _, buf = buf.partition(b"\n")
                cmd = re.fullmatch(rb"TUNE ([0-9]{1,10}) ([0-9]{1,5})", line)
                terr = re.fullmatch(rb"TUNET ([0-9]{1,10}) ([0-9]{1,5})", line)
                hot = re.fullmatch(rb"SWITCH ([0-9]{1,10}) ([0-9]{1,5}) ([0-9]{1,10})", line)
                try:
                    if line in (b"STOP", b"QUIT"):
                        backend.stop()
                        backend.close()
                        emit(b"A")
                        if line == b"QUIT":
                            failed = False
                            return
                        wait = 0.1
                        continue
                    if not (cmd or hot or terr):
                        raise ValueError("malformed command")
                    hz, tsid = map(int, (cmd or hot or terr).groups()[:2])
                    if not 70_000_000 <= hz <= 6_000_000_000 or tsid > 65535:
                        raise ValueError("invalid connector IF or TS_ID")
                    actual = backend.switch(hz, tsid, int(hot[3])) if hot else None
                    if actual is None:
                        backend.stop()
                        actual = backend.tune_t(hz, tsid) if terr else backend.tune(hz, tsid)
                        emit(b"A", str(actual).encode("ascii"))
                    else:
                        emit(b"H", str(actual).encode("ascii"))
                    next_status = 0
                    first_data = True
                except LostPeer:
                    raise
                except Exception as exc:
                    backend.failed()
                    backend.close()
                    emit(b"E", str(exc).encode("ascii", "replace")[:512])
                    wait = 0.1
                    continue
            elif len(buf) > 64:
                raise ValueError("oversized command")
            if backend.running:
                if time.monotonic() >= next_status:
                    locked = backend.status()
                    next_status = time.monotonic() + 0.2
                sent = backend.step()
                if sent and first_data:
                    if not locked:
                        locked = backend.status()
                    first_data = False
                wait = 0 if sent else 0.001
        backend.stop()
        failed = False
    finally:
        if failed:
            backend.failed()
        backend.close()


def main(backend):
    output = os.dup(1)
    os.dup2(2, 1)  # all Python and library output belongs on stderr
    if not all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (0, output)):
        raise RuntimeError("worker requires private binary pipes")
    stop = []
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.append(True))
    emit = Frames(output)
    try:
        try:
            serve(backend(emit), emit, lambda: bool(stop))
        except Exception as exc:
            if not isinstance(exc, LostPeer):
                emit(b"E", str(exc).encode("ascii", "replace")[:512])
            return 1
    except LostPeer:
        return 1
    finally:
        os.close(output)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] not in (["--hardware"], ["--hardware", "--symbols"]):
        sys.exit("Yuri worker requires explicit --hardware")
    sys.exit(main(Hardware))
