"""Static ISDB receive-IP control. Never loads PL, controls IIO, or maps guessed addresses."""
from dataclasses import dataclass
import math
from pathlib import Path
import threading
import time
import xml.etree.ElementTree as ET


MAGIC = 0x49534442
ABI = 0x00010000


class HardwareMismatch(RuntimeError):
    """The HWH or mapped device is not the supported receive IP."""


class CaptureError(RuntimeError):
    """The single-shot capture could not be read coherently."""


@dataclass(frozen=True)
class TransportPacket:
    data: bytes
    tuser: int
    generation: int

    @property
    def tsid(self):
        return self.tuser & 0xffff

    @property
    def bad(self):
        return bool(self.tuser & (1 << 16))

    @property
    def corrected(self):
        return (self.tuser >> 17) & 15

    @property
    def new_epoch(self):
        return bool(self.tuser & (1 << 21))

    @property
    def superframe_end(self):
        return bool(self.tuser & (1 << 22))


@dataclass(frozen=True)
class TmccFrame:
    value: int
    generation: int

    @property
    def bits(self):
        """B0 first, B203 last; no TMCC field interpretation is inferred."""
        return tuple((self.value >> i) & 1 for i in range(203, -1, -1))


def inspect_hwh(path, instance=None):
    """Return (instance, address) for one unambiguous 4-KiB REGISTER window."""
    root = ET.parse(Path(path)).getroot()
    modules = [m for m in root.iter('MODULE')
               if m.get('MODTYPE') == 'isdb_pynq'
               or m.get('VLNV', '').split(':')[-2:-1] == ['isdb_pynq']]
    if instance is not None:
        modules = [m for m in modules if m.get('INSTANCE') == instance]
    if len(modules) != 1:
        raise HardwareMismatch('HWH must identify exactly one isdb_pynq module; original r5 has none')
    name = modules[0].get('INSTANCE')
    ranges = [r for r in root.iter('MEMRANGE') if r.get('INSTANCE') == name]
    if len(ranges) != 1 or ranges[0].get('MEMTYPE') != 'REGISTER':
        raise HardwareMismatch('ISDB module must have exactly one REGISTER mapping')
    selected = ranges[0]
    try:
        base = int(selected.get('BASEVALUE', ''), 0)
        high = int(selected.get('HIGHVALUE', ''), 0)
    except ValueError as e:
        raise HardwareMismatch('Malformed ISDB address window') from e
    if base < 0 or high > 0xffffffff or base % 4096 or high-base+1 != 4096:
        raise HardwareMismatch('ISDB mapping must be aligned and exactly 4096 bytes')
    for other in root.iter('MEMRANGE'):
        if other is selected or other.get('MEMTYPE') != 'REGISTER':
            continue
        low2 = int(other.get('BASEVALUE', ''), 0)
        high2 = int(other.get('HIGHVALUE', ''), 0)
        if max(base, low2) <= min(high, high2):
            raise HardwareMismatch('ISDB address overlaps another REGISTER mapping')
    return name, base


class Receiver:
    """One software owner per hardware instance; MMIO provides read(offset)/write(offset,value)."""

    def __init__(self, mmio):
        self._mmio = mmio
        self._guard = threading.RLock()
        identity = tuple(self._read(a) for a in (0, 4, 8, 12))
        if (identity[:2] != (MAGIC, ABI)
                or identity[2:] not in ((1, 40000000), (2, 8126983))):
            raise HardwareMismatch('Unsupported ISDB identity: '+repr(identity))
        self.system_id, self.sample_rate = identity[2:]
        self.system = 'ISDB-S' if self.system_id == 1 else 'ISDB-T'

    @classmethod
    def from_hwh(cls, path, instance=None, *, mmio_factory=None):
        name, address = inspect_hwh(path, instance)
        if mmio_factory is None:
            from pynq import MMIO
            mmio_factory = MMIO
        receiver = cls(mmio_factory(address, 4096))
        receiver.instance, receiver.address = name, address
        return receiver

    def _read(self, address):
        return int(self._mmio.read(address)) & 0xffffffff

    def status(self):
        """Live counters, not an atomic cross-counter snapshot."""
        with self._guard:
            flags = self._read(0x14)
            return dict(system=self.system, sample_rate=self.sample_rate,
                        run=bool(self._read(0x10) & 1), online=bool(flags & 1),
                        locked=bool(flags & 2), armed=bool(flags & 4),
                        ready=bool(flags & 8), capture_error=bool(flags & 16),
                        generation=self._read(0x1c), errors=self._read(0x20),
                        adc_losses=self._read(0x24), tmcc_errors=self._read(0x28),
                        rs_bad=self._read(0x2c), packets_or_tmcc=self._read(0x30))

    def start(self):
        """Release receiver reset; external IIO/RF configuration must already be correct."""
        with self._guard:
            self._mmio.write(0x10, 1)

    def stop(self):
        """Cancel pending capture and hold this receiver in reset; leave IIO untouched."""
        with self._guard:
            self._mmio.write(0x18, 2)
            self._mmio.write(0x10, 0)

    def capture(self, timeout=2.0, poll_interval=0.001):
        """Arm once and read the next TS packet (S) or full 204-bit TMCC frame (T).

        A bad RS flag is returned as packet metadata, not hidden as an API error.
        Timeout or unstable read cancels the capture, leaving receiver RUN unchanged.
        """
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError('timeout must be finite and nonnegative')
        if not math.isfinite(poll_interval) or poll_interval <= 0:
            raise ValueError('poll_interval must be finite and positive')
        with self._guard:
            if not self._read(0x10) & 1:
                raise CaptureError('Receiver is stopped; configure RF and call start() first')
            previous = self._read(0x1c)
            deadline = time.monotonic() + timeout
            self._mmio.write(0x18, 1)
            try:
                while True:
                    flags = self._read(0x14)
                    generation = self._read(0x1c)
                    if flags & 16:
                        raise CaptureError('Hardware capture_error is set')
                    if flags & 8 and generation != previous:
                        break
                    if not self._read(0x10) & 1:
                        raise CaptureError('Receiver stopped during capture')
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('No complete '+self.system+' capture before timeout')
                    time.sleep(min(poll_interval, remaining))
                tag = self._read(0x34)
                count = 47 if self.system_id == 1 else 7
                words = [self._read(0x100+4*k) for k in range(count)]
                after_generation = self._read(0x1c)
                after_flags = self._read(0x14)
                if (after_generation != generation or after_flags & 16
                        or not after_flags & 8 or not self._read(0x10) & 1):
                    raise CaptureError('Capture changed while reading; use one owner per IP')
                if self.system_id == 1:
                    return TransportPacket(b''.join(w.to_bytes(4, 'little') for w in words), tag, generation)
                if words[-1] >> 12:
                    raise CaptureError('TMCC capture has nonzero bits above B0')
                return TmccFrame(sum(w << (32*k) for k,w in enumerate(words)), generation)
            except BaseException:
                self._mmio.write(0x18, 2)
                raise
