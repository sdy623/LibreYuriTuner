"""B2 hardware TS selection and fixed DDR receive ring. Never downloads PL."""
from dataclasses import dataclass
import math
import os
from pathlib import Path
import struct
import sys
import time
import xml.etree.ElementTree as ET

try:
    from isdb_pynq import Receiver, HardwareMismatch, inspect_hwh
except ModuleNotFoundError as exc:
    if exc.name != 'isdb_pynq':
        raise
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'isdb-pynq'/'ps'))
    from isdb_pynq import Receiver, HardwareMismatch, inspect_hwh

CAPACITY, WORDS, MASK = 32768, 49, 0xffffffff
SCRATCH_BYTES = 0x01000000
BUFFER_BYTES = CAPACITY*WORDS*4 + SCRATCH_BYTES
TOTAL_WORDS = BUFFER_BYTES//4
PS_DDR_BYTES = 0x40000000
# Opening XRT against the old "zocl" device name faulted in this Yuri kernel.
_YURI_ZOCL_DRIVER = Path('/sys/bus/platform/devices/zyxclmm_drm/driver')
DEBUG_FIELDS = ('epoch', 'flags', 'adc_losses', 'errors', 'tmcc_errors', 'rs_bad',
                'packets_or_tmcc', 'head', 'tail', 'dropped', 'malformed', 'peak',
                'level', 'accepted', 'filtered', 'ts_drops', 'ts_errors',
                'rx_overruns', 'adc_restarts', 'cycles')
# Keep allocation alive even if a Notebook cell loses its last driver reference.
# Explicit close, after DMA quiescence, releases the pin. Never use __del__ here.
_PINNED = {}


class DmaError(RuntimeError):
    pass


class DmaFault(DmaError):
    pass


class OwnershipError(DmaError):
    pass


class EpochChanged(DmaError):
    pass


class DmaCleanupError(DmaError):
    def __init__(self, receiver):
        self.receiver = receiver
        super().__init__('B2 DMA cleanup failed; the buffer remains pinned. Keep this '
                         'process/kernel alive, diagnose the failure, then retry close() '
                         'on this error\'s receiver.')


@dataclass(frozen=True)
class DmaPacket:
    data: bytes
    tuser: int
    sequence: int

    @property
    def tsid(self):
        return self.tuser & 65535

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
class DmaBatch:
    packets: tuple
    head: int
    tail: int
    epoch: int
    sequence_omissions: int

    @property
    def data(self):
        return b''.join(packet.data for packet in self.packets)


def _parameters_valid(params):
    try:
        return int(str(params['IS_S']), 0) == 1 and int(str(params['STREAM_VERSION']), 0) == 2
    except (KeyError, TypeError, ValueError):
        return False


def inspect_dma_hwh(path, instance=None):
    name, address = inspect_hwh(path, instance)
    module, = [m for m in ET.parse(Path(path)).getroot().iter('MODULE')
               if m.get('INSTANCE') == name]
    params = {p.get('NAME'): p.get('VALUE') for p in module.findall('./PARAMETERS/PARAMETER')}
    if not _parameters_valid(params):
        raise HardwareMismatch('B2 requires IS_S=1 and STREAM_VERSION=2')
    return name, address


def _static_pynq():
    """Open the corrected Yuri ZOCL device, not a PYNQ-managed Overlay."""
    if _YURI_ZOCL_DRIVER.resolve().name != 'zocl-drm':
        raise DmaError('Yuri ZOCL is not bound at zyxclmm_drm; verify the current boot '
                       'before opening XRT')
    server = sys.modules.get('pynq.pl_server')
    if server is not None and not hasattr(server, 'EmbeddedDevice'):
        raise DmaError('PYNQ was imported without XRT. Restart only the Notebook kernel '
                       'and run this B2 entry before importing PYNQ.')
    os.environ.setdefault('XILINX_XRT', '/usr')
    try:
        from pynq import Device, MMIO
        from pynq.pl_server import EmbeddedDevice
        device = Device.active_device
    except (ImportError, OSError, RuntimeError) as exc:
        raise DmaError('Cannot initialize Yuri XRT; verify the PYNQ environment and '
                       'ZOCL device access (XILINX_XRT=/usr on Yuri).') from exc
    if not isinstance(device, EmbeddedDevice):
        raise DmaError('Yuri static B2 requires PYNQ EmbeddedDevice')
    return MMIO, device


class DmaReceiver(Receiver):
    """One owner per IP. The attached buffer is device-owned until close().

    Never free, modify, or reuse it yourself while attached. Another process or
    PL reconfiguration must not access this IP during its lifetime.
    """

    def __init__(self, mmio):
        super().__init__(mmio)
        if self.system_id != 2 or (self._read(0x40), self._read(0x44), self._read(0x420), self._read(0x424)) != (0x54535432, CAPACITY, 0x54534632, SCRATCH_BYTES):
            raise HardwareMismatch('Mapped device is not TSF2/TST2 ISDB-T DMA')
        self._buffer = None
        self._owns_buffer = False
        self._pin_key = None
        self._base = None
        self._tail = None
        self._epoch = None
        self._previous_sequence = None
        self._closed = False
        self._static_device = None
        self._unbind_attempted = False

    @classmethod
    def from_hwh(cls, path, instance=None, *, mmio_factory=None):
        name, address = inspect_dma_hwh(path, instance)
        if mmio_factory is None:
            from pynq import MMIO
            mmio_factory = MMIO
        receiver = cls(mmio_factory(address, 4096))
        receiver.instance, receiver.address = name, address
        return receiver

    @classmethod
    def from_static_hwh(cls, path, instance=None):
        """Use Yuri's FSBL-loaded B2 with explicit PS DDR; do not download PL."""
        name, address = inspect_dma_hwh(path, instance)
        mmio, device = _static_pynq()
        receiver = cls(mmio(address, 4096, device=device))
        receiver.instance, receiver.address = name, address
        receiver._static_device = device
        return receiver

    @classmethod
    def from_overlay(cls, overlay, instance=None, *, mmio_factory=None):
        """Bind an already-loaded matching Overlay; never loads or reloads it."""
        if not overlay.is_loaded():
            raise HardwareMismatch('Overlay must already be loaded and match this hardware')
        candidates = [(name, info) for name, info in overlay.ip_dict.items()
                      if (instance is None or name == instance)
                      and info.get('type', '').split(':')[-2:-1] == ['isdb_pynq']]
        if len(candidates) != 1:
            raise HardwareMismatch('Overlay must contain one selected isdb_pynq IP')
        name, info = candidates[0]
        if not _parameters_valid(info.get('parameters', {})):
            raise HardwareMismatch('Overlay IP is not B2 ISDB-S')
        address, size = info.get('phys_addr'), info.get('addr_range')
        if type(address) is not int or address < 0 or address > 0xfffff000 or address % 4096 or size != 4096:
            raise HardwareMismatch('Overlay register window must be aligned and 4096 bytes')
        for other, entry in overlay.ip_dict.items():
            if other == name or 'phys_addr' not in entry or 'addr_range' not in entry:
                continue
            if max(address, entry['phys_addr']) < min(address+4096, entry['phys_addr']+entry['addr_range']):
                raise HardwareMismatch('Overlay register mappings overlap')
        if mmio_factory is None:
            from pynq import MMIO
            mmio_factory = MMIO
        receiver = cls(mmio_factory(address, 4096))
        receiver.instance, receiver.address = name, address
        return receiver

    def _open(self):
        if self._closed:
            raise DmaError('Receiver has been closed')

    def _dma_state(self):
        value = self._read(0x204)
        return dict(enabled=bool(value & 1), busy=bool(value & 2), fault=bool(value & 4))

    def _idle_stopped(self):
        self._open()
        self._exclusive()
        if self._read(0x10) & 1 or self._read(0x204) & 3:
            raise DmaError('Operation requires RX stopped and DMA disabled/idle')

    def _exclusive(self):
        key = getattr(self, 'address', getattr(self._mmio, 'base_addr', id(self._mmio)))
        if key in _PINNED and _PINNED[key][0] is not self:
            raise OwnershipError('Another driver owns this DMA buffer')

    def _bound(self):
        self._open()
        if self._buffer is None:
            raise DmaError('Attach or allocate the DDR buffer first')
        if _PINNED.get(self._pin_key, (None,))[0] is not self:
            raise OwnershipError('DMA buffer ownership changed')
        if self._read(0x200) != self._base:
            raise OwnershipError('DMA base changed outside this driver')

    def clear_queue(self):
        """Explicitly discard queued records and clear counters/faults while stopped."""
        with self._guard:
            self._idle_stopped()
            if self._buffer is not None:
                self._bound()
            self._mmio.write(0x204, 2)
            if any(self._read(a) for a in (0x48, 0x4c, 0x5c, 0x204, 0x428)):
                raise DmaError('Queue did not clear')
            if self._buffer is not None:
                self._mmio.write(0x200, self._base)
                if self._read(0x200) != self._base:
                    raise DmaError('DDR base was not restored after clear')
            self._tail = 0
            self._epoch = None
            self._previous_sequence = None

    def attach_buffer(self, buffer, *, owned=False):
        """Bind an exclusive contiguous uint32 ring. Does not free caller buffers."""
        with self._guard:
            self._idle_stopped()
            if self._buffer is not None:
                raise OwnershipError('A DDR buffer is already attached')
            if self._static_device is not None and self._read(0x200):
                raise OwnershipError('DDR base is already bound; stop its owner first')
            if self._static_device is not None and self._read(0x204) & 4:
                raise DmaFault('Existing DMA fault; inspect it before binding DDR')
            if any(self._read(a) for a in (0x48, 0x4c, 0x5c)):
                raise DmaError('Previous queue exists; explicitly clear_queue() first')
            base = int(buffer.physical_address)
            if base % 4096 or not 0x100000 <= base <= PS_DDR_BYTES-BUFFER_BYTES:
                raise ValueError('Buffer must be 4-KiB aligned within usable 1-GiB DDR')
            if (tuple(buffer.shape) != (TOTAL_WORDS,) or buffer.nbytes != BUFFER_BYTES
                    or buffer.dtype.kind != 'u' or buffer.dtype.itemsize != 4
                    or not buffer.dtype.isnative or sys.byteorder != 'little'
                    or not buffer.flags.c_contiguous):
                raise ValueError('TST2 requires one contiguous native uint32 ring and 16 MiB scratch')
            if not callable(getattr(buffer, 'flush', None)) or not callable(getattr(buffer, 'invalidate', None)):
                raise ValueError('Buffer must provide cache flush and invalidate')
            if owned and not callable(getattr(buffer, 'freebuffer', None)):
                raise ValueError('Owned buffer must provide freebuffer')
            key = getattr(self, 'address', getattr(self._mmio, 'base_addr', id(self._mmio)))
            if key in _PINNED:
                raise OwnershipError('This hardware already has an attached buffer owner')
            buffer.flush()  # eliminate dirty CPU lines BEFORE permitting DMA writes
            self.clear_queue()
            self._buffer, self._owns_buffer = buffer, bool(owned)
            self._pin_key, self._base = key, base
            _PINNED[key] = (self, buffer)
            try:
                self._mmio.write(0x200, base)
                if self._read(0x200) != base:
                    raise DmaError('Hardware rejected DDR base')
            except BaseException:
                # If the write happened but the readback failed, do not free DDR.
                self._unbind_attempted = True
                try:
                    self._idle_stopped()
                    unbound = self._read(0x200) == 0
                except Exception:
                    unbound = False
                if not unbound:
                    raise DmaCleanupError(self)
                del _PINNED[key]
                self._buffer, self._owns_buffer = None, False
                self._pin_key, self._base = None, None
                self._unbind_attempted = False
                raise

    def allocate_buffer(self, *, allocator=None):
        """Allocate the fixed 22.125-MiB TST2 ring and scratch from PYNQ's contiguous allocator."""
        with self._guard:
            self._idle_stopped()
            if self._buffer is not None:
                raise OwnershipError('A DDR buffer is already attached')
            if allocator is None:
                if self._static_device is None:
                    from pynq import allocate
                    allocator = allocate
                else:
                    allocator = self._static_device.get_memory(
                        dict(idx=0, base_address=0, size=PS_DDR_BYTES)).allocate
            buffer = allocator(shape=(TOTAL_WORDS,), dtype='u4')
            try:
                self.attach_buffer(buffer, owned=True)
            except BaseException:
                if self._buffer is not buffer:
                    buffer.freebuffer()
                raise

    def select_tsid(self, tsid=None):
        raise DmaError("TST2 does not support a PID or TSID filter")

    def start(self, timeout=2.0):
        """Arm DMA before RX. A new run requires an empty queue and no fault."""
        self._timeout(timeout)
        with self._guard:
            self._bound()
            self._idle_stopped()
            if self._read(0x204) & 4:
                raise DmaFault('DMA fault; clear_queue() before starting again')
            if self._read(0x48) != self._read(0x4c) or self._read(0x5c):
                raise DmaError('Queued data remains; drain or explicitly clear_queue()')
            self._tail = self._read(0x4c)
            self._previous_sequence = None
            self._mmio.write(0x204, 1)
            try:
                if self._read(0x204) & 5 != 1:
                    raise DmaFault('DMA did not enable cleanly')
                super().start()
                deadline = time.monotonic()+timeout
                while not self._read(0x14) & 1:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('RX did not become online')
                    time.sleep(0.0001)
                self._epoch = self._read(0x60)
            except BaseException:
                self.stop(timeout=timeout)
                raise

    @staticmethod
    def _timeout(timeout):
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError('timeout must be finite and nonnegative')

    def stop(self, timeout=2.0, *, discard_full=False):
        """Halt the producer and wait for queue + scratch idle before disabling."""
        self._timeout(timeout)
        with self._guard:
            self._open()
            self._exclusive()
            if self._buffer is None and self._read(0x204) & 7:
                raise OwnershipError("Cannot stop T DMA without its ring and scratch")
            if self._buffer is not None:
                self._bound()
            self._mmio.write(0x10, 0)
            if self._read(0x10):
                raise DmaError("T producer failed to stop; allocation remains pinned")
            deadline = time.monotonic()+timeout
            discarded = 0
            try:
                while True:
                    ctrl = self._read(0x204)
                    if ctrl & 4:
                        raise DmaFault("T AXI fault; allocation remains pinned")
                    if not (ctrl & 2 or self._read(0x5c)):
                        break
                    head, tail = self._read(0x48), self._read(0x4c)
                    available = (head-tail)&MASK
                    if available > CAPACITY:
                        raise DmaError("T occupancy invalid; allocation remains pinned")
                    if discard_full and available == CAPACITY and self._buffer is not None:
                        if self._tail != tail:
                            raise OwnershipError("T DDR consumer changed; allocation remains pinned")
                        if self._epoch is not None:
                            self._check_consumer(self._epoch, tail)
                        self._mmio.write(0x4c, head)
                        if self._read(0x4c) != head:
                            raise OwnershipError("T discard readback failed; allocation remains pinned")
                        self._tail = head
                        discarded += available
                    if time.monotonic() >= deadline:
                        raise TimeoutError("T FIFO or scratch not idle; buffer remains pinned")
                    time.sleep(0.0001)
                self._mmio.write(0x204, 0)
                if any(self._read(a) for a in (0x10, 0x204, 0x5c)):
                    raise DmaError("T stop readback failed; allocation remains pinned")
                self._mmio.write(0x18, 2)
            finally:
                if discarded:
                    print("TST2 explicit close discarded full-ring records: %d"%discarded,
                          file=sys.stderr, flush=True)

    def close(self, timeout=2.0):
        """Stop, explicitly discard queues/unbind DDR, then release our allocation.

        To salvage completed packets first use stop(), read(), then close().
        A timeout or failed unbind retains the buffer pin for a later safe retry.
        """
        with self._guard:
            if self._closed:
                return
            if self._buffer is not None:
                # A previous close may have cleared BASE before readback failed.
                if self._unbind_attempted and not self._read(0x200):
                    self._idle_stopped()
                else:
                    self.stop(timeout, discard_full=True)
                    self._unbind_attempted = True
                    self._mmio.write(0x204, 2)
                if any(self._read(a) for a in (0x200, 0x204, 0x48, 0x4c, 0x5c, 0x428)):
                    raise DmaError('DMA unbind failed; allocation remains pinned')
                if self._owns_buffer:
                    self._buffer.freebuffer()
                del _PINNED[self._pin_key]
                self._buffer = None
            self._closed = True

    def __enter__(self):
        self._open()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def status(self):
        with self._guard:
            self._open()
            return self._status()

    def _status(self):
        result = super().status()
        head, tail = self._read(0x48), self._read(0x4c)
        result['dma'] = dict(self._dma_state(), head=head, tail=tail, base=self._read(0x200),
                             occupancy=(head-tail)&MASK, attached=self._buffer is not None)
        result['ts_filter'] = self._read(0x6c)
        return result

    def debug_snapshot(self):
        with self._guard:
            self._open()
            before = self._read(0x80)
            self._mmio.write(0x80, 1)
            generation = self._read(0x80)
            result = {key: self._read(0x84+4*i) for i, key in enumerate(DEBUG_FIELDS)}
            if generation != (before+1)&MASK or self._read(0x80) != generation:
                raise OwnershipError('Diagnostic snapshot changed during read')
            return dict(result, generation=generation)

    def _check_consumer(self, epoch, tail):
        self._bound()
        if self._read(0x60) != epoch:
            raise EpochChanged('RX restarted while reading DDR; batch not released')
        if self._read(0x4c) != tail:
            raise OwnershipError('DDR consumer changed outside this driver')

    def read(self, max_packets=256, *, allow_fault=False):
        """Copy committed packets, then release. May drain DDR after stop().

        sequence_omissions includes deliberate hardware-filter omissions and is
        NOT a loss counter. Use debug_snapshot().dropped for FIFO overflow.
        allow_fault=True permits salvage of committed records after a DMA error.
        """
        if type(max_packets) is not int or not 1 <= max_packets <= CAPACITY:
            raise ValueError('max_packets must be in 1..32768')
        raise DmaError('TST2 has no TSR2 tags; use TsRing')
        with self._guard:
            self._bound()
            epoch, tail, head = (self._read(a) for a in (0x60, 0x4c, 0x48))
            if self._epoch is not None and self._epoch != epoch:
                raise EpochChanged('RX epoch changed; stop and explicitly clear_queue()')
            if self._tail is not None and self._tail != tail:
                raise OwnershipError('DDR consumer changed outside this driver')
            if self._read(0x204) & 4 and not allow_fault:
                raise DmaFault('DMA write failed; stop, inspect, optionally read(allow_fault=True)')
            available = (head-tail)&MASK
            if available > CAPACITY:
                raise DmaError('Invalid DDR queue occupancy')
            count, copied, packets, omissions = min(available, max_packets), 0, [], 0
            previous = self._previous_sequence
            while copied < count:
                slot = (tail+copied) % CAPACITY
                chunk = min(count-copied, CAPACITY-slot)
                view = self._buffer[slot*WORDS:(slot+chunk)*WORDS]
                view.invalidate()
                try:
                    raw = memoryview(view).cast('B').tobytes()
                except TypeError:
                    words = view.copy()
                    raw = struct.pack('<{}I'.format(chunk*WORDS), *(int(v)&MASK for v in words))
                for offset in range(0, len(raw), 196):
                    payload = raw[offset:offset+188]
                    tag, sequence = struct.unpack_from('<II', raw, offset+188)
                    if payload[0] != 0x47 or tag & ~0x7fffff:
                        raise DmaError('Invalid committed record; DDR tail not advanced')
                    if previous is not None:
                        omissions += (sequence-previous-1)&MASK
                    previous = sequence
                    packets.append(DmaPacket(payload, tag, sequence))
                copied += chunk
            self._check_consumer(epoch, tail)
            next_tail = (tail+count)&MASK
            if count:
                self._mmio.write(0x4c, next_tail)
                self._check_consumer(epoch, next_tail)
            self._epoch, self._tail, self._previous_sequence = epoch, next_tail, previous
            return DmaBatch(tuple(packets), head, next_tail, epoch, omissions)

    def record(self, path, seconds, *, max_packets=512, poll_interval=0.001):
        """Save pure TS to a NEW file. Hardware selection and start are explicit."""
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError('seconds must be finite and positive')
        if not math.isfinite(poll_interval) or poll_interval <= 0:
            raise ValueError('poll_interval must be finite and positive')
        if type(max_packets) is not int or not 1 <= max_packets <= CAPACITY:
            raise ValueError('max_packets must be in 1..32768')
        result = dict(packets=0, bytes=0, sequence_omissions=0)
        started = time.monotonic()
        deadline = started+seconds
        with open(path, 'xb') as output:
            while time.monotonic() < deadline:
                batch = self.read(max_packets)
                payload = batch.data
                output.write(payload)
                result['packets'] += len(batch.packets)
                result['bytes'] += len(payload)
                result['sequence_omissions'] += batch.sequence_omissions
                if not batch.packets:
                    time.sleep(min(poll_interval, max(0, deadline-time.monotonic())))
        result['elapsed_seconds'] = time.monotonic()-started
        result['debug'] = self.debug_snapshot()
        return result


def check_static_dma(hwh):
    """Verify idle B2 register/ring lifecycle without enabling RX or DMA."""
    rx = DmaReceiver.from_static_hwh(hwh)
    # B2 CLEAR is required to detach (writing zero to BASE is not supported).
    # Do not clear any pending record, fault, old counters, or foreign binding.
    regs = (0x48, 0x4c, 0x50, 0x54, 0x58, 0x5c, 0x64, 0x68)

    def idle(status, base):
        dma = status['dma']
        return not (status['run'] or status['online'] or dma['enabled'] or
                    dma['busy'] or dma['fault']) and dma['base'] == base

    with rx._guard:
        rx._idle_stopped()
        before = rx.status()
        if not idle(before, 0) or any(rx._read(addr) for addr in regs):
            raise DmaError('DMA check needs an unbound idle B2 with no previous queue, '
                           'fault or DMA counters; nothing was cleared.')
        try:
            rx.allocate_buffer()
            bound = rx.status()
            physical_address = rx._base
            if not idle(bound, physical_address) or bound['dma']['head'] or bound['dma']['tail']:
                raise DmaError('DMA changed state while binding the idle test ring')
        except DmaCleanupError as exc:
            # The finally block attempts release again before reporting failure.
            raise DmaError('DDR binding could not be verified') from exc.__cause__
        finally:
            try:
                rx.close()
            except BaseException as exc:
                raise DmaCleanupError(rx) from exc
        after = rx._status()
        if not idle(after, 0) or after['dma']['head'] or after['dma']['tail']:
            raise DmaError('B2 did not return to unbound idle after DMA check')
    return dict(level='idle-ddr-ring', buffer_bytes=BUFFER_BYTES,
                physical_address=physical_address, before=before, bound=bound, after=after,
                rx_started=False, dma_enabled=False, records_written=0, pl_to_ddr_verified=False)
