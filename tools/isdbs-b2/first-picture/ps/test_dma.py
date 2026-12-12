"""Offline register/DDR contract tests. Actual AXI and IQ replay are separate."""
from pathlib import Path
import builtins
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace as NS

from isdb_dma import (DmaReceiver, DmaError, DmaFault, DmaCleanupError, OwnershipError,
                      EpochChanged, HardwareMismatch, CAPACITY, WORDS,
                      BUFFER_BYTES, check_static_dma, inspect_dma_hwh, _static_pynq)


class View:
    def __init__(self, owner, start, stop):
        self.owner, self.start, self.stop = owner, start, stop
        self.invalid = False

    def invalidate(self):
        self.invalid = True
        self.owner.invalidates.append((self.start, self.stop))

    def copy(self):
        assert self.invalid, 'CPU accessed stale cache'
        if self.owner.on_copy:
            self.owner.on_copy()
        return [self.owner.words.get(i, 0) for i in range(self.start, self.stop)]


class Buffer:
    def __init__(self, physical_address=0x10000000):
        self.physical_address = physical_address
        self.shape = (CAPACITY*WORDS,)
        self.nbytes = BUFFER_BYTES
        self.dtype = NS(kind='u', itemsize=4, isnative=True)
        self.flags = NS(c_contiguous=True)
        self.words, self.invalidates = {}, []
        self.flushed = self.freed = False
        self.on_copy = None

    def flush(self):
        self.flushed = True

    def invalidate(self):
        raise AssertionError('Do not invalidate the whole ring each batch')

    def __getitem__(self, key):
        return View(self, key.start, key.stop)

    def freebuffer(self):
        self.freed = True

    def packet(self, slot, sequence=0, tag=0x4010, fill=0x33):
        data = bytes([0x47])+bytes([fill])*187
        words = struct.unpack('<47I', data)+(tag, sequence)
        self.words.update({slot*WORDS+i: v for i, v in enumerate(words)})
        return data


class Bus:
    def __init__(self):
        self.r = {0: 0x49534442, 4: 0x10000, 8: 1, 12: 40000000,
                  0x40: 0x54535232, 0x44: CAPACITY, 0x60: 0}
        self.writes = []
        self.busy_reads = 0
        self.disable_requested = False
        self.fail_base = self.fail_enable = self.never_online = False
        self.fail_clear = False
        self.on_write_tail = None

    def read(self, addr):
        if addr == 0x204 and self.disable_requested and self.busy_reads:
            self.busy_reads -= 1
            if not self.busy_reads:
                self.r[0x204] &= ~2
        return self.r.get(addr, 0)

    def write(self, addr, value):
        self.writes.append((addr, value))
        if addr == 0x200:
            assert not self.r.get(0x10) and not self.r.get(0x204, 0)&3
            assert self.r.get(0x48, 0) == self.r.get(0x4c, 0) == 0
            if not self.fail_base:
                self.r[addr] = value
        elif addr == 0x204:
            if value == 2:
                assert not self.r.get(0x10) and not self.r.get(0x204, 0)&3
                if self.fail_clear:
                    return
                for a in (0x48, 0x4c, 0x50, 0x54, 0x58, 0x5c, 0x64, 0x68, 0x200, 0x204):
                    self.r[a] = 0
            elif value == 0:
                self.r[addr] = self.r.get(addr, 0)&6
                self.disable_requested = True
            elif value == 1:
                assert self.r.get(0x200)
                if not self.fail_enable:
                    self.r[addr] = self.r.get(addr, 0)|1
                self.disable_requested = False
            else:
                raise AssertionError(value)
        elif addr == 0x10:
            if value and not self.r.get(addr):
                self.r[0x60] += 1
            self.r[addr] = value
            self.r[0x14] = 0 if self.never_online else value*3
        elif addr == 0x80:
            self.r[0x80] = (self.r.get(0x80, 0)+1)&0xffffffff
        elif addr == 0x4c:
            self.r[addr] = value
            if self.on_write_tail:
                self.on_write_tail()
        else:
            self.r[addr] = value


class TestDma(unittest.TestCase):
    def setUp(self):
        self.bus, self.buffer = Bus(), Buffer()
        self.rx = DmaReceiver(self.bus)

    def tearDown(self):
        self.bus.r[0x204] = 0
        self.bus.r[0x200] = self.buffer.physical_address
        self.bus.busy_reads = 0
        if self.rx._buffer is not None:
            self.rx.close()

    def bind(self, owned=False):
        self.rx.attach_buffer(self.buffer, owned=owned)

    def populated(self, count=2):
        self.bind()
        self.rx.start()
        data = [self.buffer.packet(i, i, 0x4010 if i%2 == 0 else 0x7fe0) for i in range(count)]
        self.bus.r[0x48] = count
        return data

    def test_select_single_register_write(self):
        self.rx.select_tsid(0x4010)
        self.assertEqual(self.bus.writes, [(0x6c, 0x14010)])
        self.rx.select_tsid(None)
        self.assertEqual(self.bus.writes[-1], (0x6c, 0))

    def test_select_invalid(self):
        for v in (-1, 65536, True, 4.0, '1'):
            with self.assertRaises(ValueError):
                self.rx.select_tsid(v)
        self.assertFalse(self.bus.writes)

    def test_buffer_bound_before_rx(self):
        self.bind()
        self.assertTrue(self.buffer.flushed)
        self.rx.start()
        self.assertLess(self.bus.writes.index((0x204, 1)), self.bus.writes.index((0x10, 1)))
        self.assertEqual(self.rx.status()['dma']['occupancy'], 0)

    def test_start_without_buffer(self):
        with self.assertRaises(DmaError):
            self.rx.start()
        self.assertFalse(self.bus.writes)

    def test_reject_old_identity(self):
        self.bus.r[0x40] -= 1
        with self.assertRaises(HardwareMismatch):
            DmaReceiver(self.bus)

    def test_invalid_buffer_addresses(self):
        for addr in (0, 0xfffff, 0x100001, 0x3f9e1000):
            self.buffer.physical_address = addr
            with self.assertRaises(ValueError):
                self.bind()
        self.assertFalse(self.bus.writes)

    def test_invalid_buffer_shape_dtype(self):
        self.buffer.shape = (1, CAPACITY*WORDS)
        with self.assertRaises(ValueError):
            self.bind()
        self.buffer.shape = (CAPACITY*WORDS,)
        self.buffer.dtype.isnative = False
        with self.assertRaises(ValueError):
            self.bind()
        self.buffer.dtype.isnative = True
        self.buffer.flags.c_contiguous = False
        with self.assertRaises(ValueError):
            self.bind()

    def test_attach_does_not_discard_old_queue(self):
        self.bus.r[0x48] = 1
        with self.assertRaises(DmaError):
            self.bind()
        self.assertFalse(self.bus.writes)
        self.rx.clear_queue()
        self.bind()

    def test_attach_rejects_active_dma(self):
        self.bus.r[0x204] = 1
        with self.assertRaises(DmaError):
            self.bind()
        self.assertFalse(self.bus.writes)

    def test_owned_allocation_freed_after_close(self):
        calls = []
        self.rx.allocate_buffer(allocator=lambda **kw: calls.append(kw) or self.buffer)
        self.assertEqual(calls, [dict(shape=(CAPACITY*WORDS,), dtype='u4')])
        self.rx.start()
        self.rx.close()
        self.assertTrue(self.buffer.freed)
        self.assertEqual(self.bus.r[0x200], 0)
        self.rx.close()

    def test_allocate_rejected_buffer_freed(self):
        self.buffer.physical_address = 1
        with self.assertRaises(ValueError):
            self.rx.allocate_buffer(allocator=lambda **kw: self.buffer)
        self.assertTrue(self.buffer.freed)

    def test_rejected_base_does_not_pin_unused_allocation(self):
        self.bus.fail_base = True
        with self.assertRaisesRegex(DmaError, 'rejected DDR base'):
            self.rx.allocate_buffer(allocator=lambda **kw: self.buffer)
        self.assertTrue(self.buffer.freed)
        self.assertIsNone(self.rx._buffer)

    def test_base_readback_error_retains_maybe_bound_allocation(self):
        original_read = self.bus.read
        failed = False

        def read(addr):
            nonlocal failed
            if addr == 0x200 and original_read(addr) and not failed:
                failed = True
                raise OSError('injected BASE readback failure')
            return original_read(addr)

        with patch.object(self.bus, 'read', side_effect=read):
            with self.assertRaises(DmaCleanupError) as err:
                self.rx.allocate_buffer(allocator=lambda **kw: self.buffer)
        self.assertIs(err.exception.receiver, self.rx)
        self.assertEqual(self.bus.r[0x200], self.buffer.physical_address)
        self.assertFalse(self.buffer.freed)
        self.rx.close()
        self.assertTrue(self.buffer.freed)

    def test_retry_close_after_base_cleared_but_readback_failed(self):
        self.bind(owned=True)
        original_read = self.bus.read

        def read(addr):
            if addr == 0x200 and original_read(addr) == 0:
                raise OSError('injected CLEAR readback failure')
            return original_read(addr)

        with patch.object(self.bus, 'read', side_effect=read):
            with self.assertRaises(OSError):
                self.rx.close()
        self.assertFalse(self.buffer.freed)
        self.assertEqual(self.bus.r[0x200], 0)
        self.rx.close()
        self.assertTrue(self.buffer.freed)

    def test_external_buffer_not_freed(self):
        self.bind()
        self.rx.close()
        self.assertFalse(self.buffer.freed)
        self.assertEqual(self.bus.r[0x200], 0)

    def test_close_unbind_failure_keeps_pin(self):
        self.bind(owned=True)
        self.bus.fail_clear = True
        with self.assertRaises(DmaError):
            self.rx.close()
        self.assertIs(self.rx._buffer, self.buffer)
        self.assertFalse(self.buffer.freed)
        self.bus.fail_clear = False

    def test_context_closes_after_exception(self):
        self.bind(owned=True)
        with self.assertRaisesRegex(RuntimeError, 'cell error'):
            with self.rx:
                self.rx.start()
                raise RuntimeError('cell error')
        self.assertTrue(self.buffer.freed)
        self.assertEqual(self.bus.r[0x200], 0)
        with self.assertRaises(DmaError):
            self.rx.select_tsid(1)

    def test_next_notebook_instance_after_close(self):
        self.bind(owned=True)
        self.rx.start()
        self.rx.close()
        other = DmaReceiver(self.bus)
        replacement = Buffer()
        with other:
            other.attach_buffer(replacement, owned=True)
            other.start()
        self.assertTrue(replacement.freed)

    def test_timeout_pins_buffer_and_leaves_rx_running(self):
        self.bind(owned=True)
        self.rx.start()
        self.bus.r[0x204] = 3
        with self.assertRaises(TimeoutError):
            self.rx.close(timeout=0)
        self.assertFalse(self.buffer.freed)
        self.assertEqual(self.bus.r[0x10], 1)
        self.assertIs(self.rx._buffer, self.buffer)
        self.bus.r[0x204] = 0
        self.rx.close()
        self.assertTrue(self.buffer.freed)

    def test_stop_waits_for_completion(self):
        self.bind()
        self.rx.start()
        self.bus.r[0x204] = 3
        self.bus.busy_reads = 3
        self.rx.stop()
        self.assertEqual(self.bus.busy_reads, 0)
        self.assertEqual(self.bus.r[0x10], 0)
        self.assertFalse(self.buffer.freed)

    def test_other_owner_rejected(self):
        self.bind()
        other = DmaReceiver(self.bus)
        for fn in (lambda: other.attach_buffer(Buffer()), other.clear_queue,
                   other.stop, lambda: other.select_tsid(0x4010)):
            with self.assertRaises(OwnershipError):
                fn()

    def test_invalidate_only_committed_range(self):
        data = self.populated()
        batch = self.rx.read(1)
        self.assertEqual(batch.data, data[0])
        self.assertEqual(self.buffer.invalidates, [(0, 49)])
        self.assertEqual(self.bus.r[0x4c], 1)
        self.assertEqual(self.rx.read().data, data[1])

    def test_live_select_does_not_hide_old_records(self):
        data = self.populated()
        self.rx.select_tsid(0x7fe0)
        batch = self.rx.read()
        self.assertEqual(batch.data, b''.join(data))
        self.assertEqual([p.tsid for p in batch.packets], [0x4010, 0x7fe0])

    def test_filter_gaps_not_reported_as_loss(self):
        self.populated()
        self.buffer.packet(1, 25)
        batch = self.rx.read()
        self.assertEqual(batch.sequence_omissions, 24)
        self.assertEqual(len(batch.packets), 2)

    def test_metadata(self):
        self.populated(1)
        self.buffer.packet(0, 15, 0x4010 | 1<<16 | 6<<17 | 1<<21 | 1<<22)
        packet, = self.rx.read().packets
        self.assertTrue(packet.bad and packet.new_epoch and packet.superframe_end)
        self.assertEqual((packet.corrected, packet.sequence), (6, 15))

    def test_ddr_and_count_wrap(self):
        self.bind()
        self.rx.start()
        self.rx._tail = self.bus.r[0x4c] = 0xffffffff
        self.bus.r[0x48] = 1
        one = self.buffer.packet(CAPACITY-1, 0xffffffff)
        two = self.buffer.packet(0, 0)
        batch = self.rx.read()
        self.assertEqual(batch.data, one+two)
        self.assertEqual((batch.tail, batch.sequence_omissions), (1, 0))
        self.assertEqual(self.buffer.invalidates, [((CAPACITY-1)*49, CAPACITY*49), (0, 49)])

    def test_bad_record_no_release(self):
        self.populated()
        self.buffer.words[0] = 0
        with self.assertRaises(DmaError):
            self.rx.read()
        self.assertEqual(self.bus.r[0x4c], 0)

    def test_epoch_change_during_copy_no_release(self):
        self.populated()
        self.buffer.on_copy = lambda: self.bus.r.update({0x60: 9})
        with self.assertRaises(EpochChanged):
            self.rx.read()
        self.assertEqual(self.bus.r[0x4c], 0)

    def test_tail_change_during_copy_rejected(self):
        self.populated()
        self.buffer.on_copy = lambda: self.bus.r.update({0x4c: 1})
        with self.assertRaises(OwnershipError):
            self.rx.read()

    def test_base_change_rejected(self):
        self.bind()
        self.bus.r[0x200] += 4096
        with self.assertRaises(OwnershipError):
            self.rx.read()

    def test_fault_salvage_and_clear(self):
        data = self.populated()
        self.bus.r[0x204] |= 4
        with self.assertRaises(DmaFault):
            self.rx.read()
        self.rx.stop()
        self.assertEqual(self.rx.read(allow_fault=True).data, b''.join(data))
        with self.assertRaises(DmaFault):
            self.rx.start()
        self.rx.clear_queue()
        self.assertEqual(self.bus.r[0x200], self.buffer.physical_address)
        self.rx.start()

    def test_clear_rejected_running(self):
        self.bind()
        self.rx.start()
        with self.assertRaises(DmaError):
            self.rx.clear_queue()

    def test_resume_requires_no_fifo_data(self):
        self.bind()
        self.bus.r[0x5c] = 1
        with self.assertRaises(DmaError):
            self.rx.start()
        self.rx.clear_queue()
        self.rx.start()

    def test_start_timeout_safely_stops(self):
        self.bind(owned=True)
        self.bus.never_online = True
        with self.assertRaises(TimeoutError):
            self.rx.start(timeout=0)
        self.assertEqual(self.bus.r[0x204], 0)
        self.assertEqual(self.bus.r[0x10], 0)
        self.assertFalse(self.buffer.freed)

    def test_enable_rejected(self):
        self.bind()
        self.bus.fail_enable = True
        with self.assertRaises(DmaFault):
            self.rx.start()
        self.assertEqual(self.bus.r.get(0x10, 0), 0)

    def test_read_invalid_size(self):
        self.bind()
        for n in (0, -1, CAPACITY+1, True, 2.0):
            with self.assertRaises(ValueError):
                self.rx.read(n)

    def test_snapshot(self):
        for i in range(20):
            self.bus.r[0x84+4*i] = i
        snap = self.rx.debug_snapshot()
        self.assertEqual((snap['generation'], snap['head'], snap['filtered']), (1, 7, 14))

    def test_record_pure_ts_and_no_overwrite(self):
        expected = b''.join(self.populated())
        clock = iter(x/1000 for x in range(100))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'capture.ts'
            with patch('isdb_dma.time.monotonic', side_effect=lambda: next(clock)), patch('isdb_dma.time.sleep'):
                report = self.rx.record(target, 0.01)
            self.assertEqual(target.read_bytes(), expected)
            self.assertEqual(report['packets'], 2)
            with self.assertRaises(FileExistsError):
                self.rx.record(target, 0.001)
            self.assertEqual(target.read_bytes(), expected)

    def test_hwh_version_before_mmio(self):
        xml = '''<SYSTEM><MODULE MODTYPE="isdb_pynq" INSTANCE="rx"><PARAMETERS>
        <PARAMETER NAME="IS_S" VALUE="1"/><PARAMETER NAME="STREAM_VERSION" VALUE="{}"/>
        </PARAMETERS></MODULE><MEMRANGE INSTANCE="rx" MEMTYPE="REGISTER"
        BASEVALUE="0x43c00000" HIGHVALUE="0x43c00fff"/></SYSTEM>'''
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'system.hwh'
            path.write_text(xml.format(1))
            with self.assertRaises(HardwareMismatch):
                DmaReceiver.from_hwh(path, mmio_factory=lambda *a: self.fail('mapped old HWH'))
            path.write_text(xml.format(2))
            self.assertEqual(inspect_dma_hwh(path), ('rx', 0x43c00000))
            rx = DmaReceiver.from_hwh(path, mmio_factory=lambda *a: self.bus)
            self.assertEqual(rx.address, 0x43c00000)

    def test_overlay_loaded_and_version(self):
        entry = dict(type='xilinx.com:module_ref:isdb_pynq:1.0', phys_addr=0x43c00000,
                     addr_range=4096, parameters=dict(IS_S='1', STREAM_VERSION='2'))
        ov = NS(is_loaded=lambda: True, ip_dict={'rx': entry})
        rx = DmaReceiver.from_overlay(ov, mmio_factory=lambda *a: self.bus)
        self.assertEqual(rx.instance, 'rx')
        ov.is_loaded = lambda: False
        with self.assertRaises(HardwareMismatch):
            DmaReceiver.from_overlay(ov, mmio_factory=lambda *a: self.fail('mapped unloaded'))
        ov.is_loaded = lambda: True
        entry['parameters']['STREAM_VERSION'] = '1'
        with self.assertRaises(HardwareMismatch):
            DmaReceiver.from_overlay(ov, mmio_factory=lambda *a: self.fail('mapped B1'))


class TestStaticDma(unittest.TestCase):
    hwh_xml = '''<SYSTEM><MODULE MODTYPE="isdb_pynq" INSTANCE="rx"><PARAMETERS>
        <PARAMETER NAME="IS_S" VALUE="1"/><PARAMETER NAME="STREAM_VERSION" VALUE="{}"/>
        </PARAMETERS></MODULE><MEMRANGE INSTANCE="rx" MEMTYPE="REGISTER"
        BASEVALUE="0x43c00000" HIGHVALUE="0x43c00fff"/></SYSTEM>'''

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.hwh = Path(temp.name)/'system.hwh'
        self.hwh.write_text(self.hwh_xml.format(2))
        self.bus, self.buffer = Bus(), Buffer()
        self.memory_calls, self.allocate_calls, self.mmio_calls = [], [], []

        def alloc(**kwargs):
            self.allocate_calls.append(kwargs)
            return self.buffer

        def memory(desc):
            self.memory_calls.append(desc)
            return NS(allocate=alloc)

        self.device = NS(get_memory=memory)

        def mmio(address, size, *, device):
            self.mmio_calls.append((address, size, device))
            return self.bus
        self.mmio = mmio

    def test_missing_correct_zocl_stops_before_pynq(self):
        with patch('isdb_dma._YURI_ZOCL_DRIVER', Path('nonexistent/driver')):
            with patch.dict(sys.modules, {'pynq': None}):
                with self.assertRaisesRegex(DmaError, 'ZOCL is not bound'):
                    _static_pynq()

    def test_stale_kernel_has_an_actionable_error(self):
        with patch('isdb_dma._YURI_ZOCL_DRIVER', Path('zocl-drm')):
            with patch.dict(sys.modules, {'pynq.pl_server': NS()}):
                with self.assertRaisesRegex(DmaError, 'Restart only the Notebook kernel'):
                    _static_pynq()

    def test_xrt_configured_before_first_pynq_import(self):
        class EmbeddedDevice:
            pass
        device = EmbeddedDevice()
        modules = {'pynq': NS(Device=NS(active_device=device), MMIO=self.mmio),
                   'pynq.pl_server': NS(EmbeddedDevice=EmbeddedDevice)}
        real_import = builtins.__import__
        seen = []

        def import_(name, *args, **kwargs):
            if name in modules:
                seen.append((name, os.environ.get('XILINX_XRT')))
                return modules[name]
            return real_import(name, *args, **kwargs)

        with patch('isdb_dma._YURI_ZOCL_DRIVER', Path('zocl-drm')):
            with patch.dict(os.environ), patch.dict(sys.modules):
                os.environ.pop('XILINX_XRT', None)
                sys.modules.pop('pynq.pl_server', None)
                with patch.object(builtins, '__import__', side_effect=import_):
                    self.assertEqual(_static_pynq(), (self.mmio, device))
        self.assertEqual(seen, [('pynq', '/usr'), ('pynq.pl_server', '/usr')])

    def test_old_hwh_rejected_before_xrt(self):
        self.hwh.write_text(self.hwh_xml.format(1))
        with patch('isdb_dma._static_pynq', side_effect=AssertionError('opened XRT')):
            with self.assertRaises(HardwareMismatch):
                DmaReceiver.from_static_hwh(self.hwh)

    def test_live_identity_rejected_before_ddr(self):
        self.bus.r[0x40] -= 1
        with patch('isdb_dma._static_pynq', return_value=(self.mmio, self.device)):
            with self.assertRaises(HardwareMismatch):
                DmaReceiver.from_static_hwh(self.hwh)
        self.assertFalse(self.memory_calls or self.bus.writes)

    def test_idle_probe_uses_explicit_ddr_and_never_arms(self):
        with patch('isdb_dma._static_pynq', return_value=(self.mmio, self.device)):
            report = check_static_dma(self.hwh)
        json.dumps(report)
        self.assertEqual(self.mmio_calls, [(0x43c00000, 4096, self.device)])
        self.assertEqual(self.memory_calls, [dict(idx=0, base_address=0, size=0x40000000)])
        self.assertEqual(self.allocate_calls, [dict(shape=(CAPACITY*WORDS,), dtype='u4')])
        self.assertTrue(self.buffer.flushed and self.buffer.freed)
        self.assertEqual(report['buffer_bytes'], BUFFER_BYTES)
        self.assertEqual(report['physical_address'], self.buffer.physical_address)
        self.assertEqual(report['bound']['dma']['base'], self.buffer.physical_address)
        self.assertEqual(report['before']['dma']['base'], report['after']['dma']['base'])
        self.assertFalse(report['after']['dma']['attached'])
        self.assertFalse(report['dma_enabled'] or report['rx_started'] or report['pl_to_ddr_verified'])
        self.assertEqual(report['records_written'], 0)
        self.assertNotIn((0x204, 1), self.bus.writes)
        self.assertNotIn((0x10, 1), self.bus.writes)

    def test_idle_probe_preserves_foreign_binding_queue_and_diagnostics(self):
        with patch('isdb_dma._static_pynq', return_value=(self.mmio, self.device)):
            for reg in (0x10, 0x204, 0x200, 0x48, 0x4c, 0x5c, 0x50, 0x54, 0x58, 0x64, 0x68):
                with self.subTest(register=hex(reg)):
                    self.bus.r[reg] = 1
                    with self.assertRaises(DmaError):
                        check_static_dma(self.hwh)
                    self.assertEqual(self.bus.r[reg], 1)
                    self.bus.r[reg] = 0
            self.bus.r[0x204] = 4
            with self.assertRaises(DmaError):
                check_static_dma(self.hwh)
        self.assertFalse(self.memory_calls or self.bus.writes)
        self.assertEqual(self.bus.r[0x204], 4)

    def test_probe_unbind_failure_reports_retained_receiver(self):
        real_write = self.bus.write

        def write(reg, val):
            if (reg, val) == (0x204, 2) and self.bus.r.get(0x200):
                self.bus.fail_clear = True
            real_write(reg, val)

        with patch('isdb_dma._static_pynq', return_value=(self.mmio, self.device)):
            with patch.object(self.bus, 'write', side_effect=write):
                with self.assertRaises(DmaCleanupError) as err:
                    check_static_dma(self.hwh)
        self.assertFalse(self.buffer.freed)
        self.bus.fail_clear = False
        err.exception.receiver.close()
        self.assertTrue(self.buffer.freed)
        self.assertEqual(self.bus.r[0x200], 0)

    def test_static_allocation_failure_does_not_use_overlay_default(self):
        def fail(_):
            raise RuntimeError('no contiguous CMA')
        self.device.get_memory = fail
        with patch('isdb_dma._static_pynq', return_value=(self.mmio, self.device)):
            with self.assertRaisesRegex(RuntimeError, 'no contiguous CMA'):
                check_static_dma(self.hwh)
        self.assertFalse(self.bus.writes)

    def test_legacy_hwh_uses_default_allocator(self):
        calls = []

        def legacy_allocate(**kw):
            calls.append(kw)
            return self.buffer

        with patch.dict(sys.modules, {'pynq': NS(allocate=legacy_allocate)}):
            with DmaReceiver.from_hwh(self.hwh, mmio_factory=lambda *a: self.bus) as rx:
                rx.allocate_buffer()
        self.assertEqual(calls, [dict(shape=(CAPACITY*WORDS,), dtype='u4')])
        self.assertFalse(self.memory_calls)


if __name__ == '__main__':
    unittest.main()
