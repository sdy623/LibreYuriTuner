"""One recoverable Notebook session for an already-loaded static B2 design.

Create ``board = Board(hwh, confirmed=True)`` only after confirming the current
bitstream and idle IIO clients. ``with board as tv`` yields the same Tuner API
as replay. This module never loads an overlay or changes a boot image.

If close times out, keep the kernel alive and retry ``Board.current().close()``.
The live session is held strongly even if a Notebook cell overwrites its name.
"""
from pathlib import Path
import sys
import threading

from receiver import Tuner
from rf import Radio


_active = None
_guard = threading.RLock()
DEFAULT_B2_HWH = Path('/opt/libreyuridtv/b2/system.hwh')


def _dma_module():
    try:
        import isdb_dma
    except ModuleNotFoundError as exc:
        if exc.name != 'isdb_dma':
            raise
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ps'))
        import isdb_dma
    return isdb_dma


def check_idle_dma(hwh=DEFAULT_B2_HWH, *, confirmed=False):
    """Check the already-loaded B2 ring without entering a Radio session."""
    if confirmed is not True:
        raise PermissionError('确认静态 B2 已启动且无人使用后，再启用 CONFIRM_DMA。')
    with _guard:
        if _active is not None:
            raise RuntimeError('仍有未释放的板端会话。请先在恢复单元重试关闭。')
        return _dma_module().check_static_dma(hwh)


class BoardCleanupError(RuntimeError):
    """The operation and its cleanup failed; both exceptions are retained."""
    def __init__(self, operation_error, cleanup_error):
        self.operation_error = operation_error
        self.cleanup_error = cleanup_error
        super().__init__('Operation failed: %s; cleanup failed: %s. '
                         'Keep this kernel alive; retry Board.current().close().'
                         % (operation_error, cleanup_error))


class Board:
    """Own Radio and DMA, returning a borrowed Tuner from __enter__.

    ``confirmed=True`` asserts separately authorized hardware use, a matching
    static B2 HWH/bitstream and no other IIO or PL owner. It does not establish
    those facts. Construction alone accesses neither files nor hardware.

    Only one Board can be open in this process. Radio's advisory Linux lock
    also excludes cooperating RF sessions; it cannot stop arbitrary clients.
    ``rx`` and ``radio`` remain available for diagnosis after cleanup fails.
    """
    def __init__(self, hwh, *, confirmed=False, **radio_kwargs):
        self.hwh = hwh
        self.confirmed = confirmed
        self.radio_kwargs = dict(radio_kwargs)
        self.rx = self.radio = self.tuner = None
        self.state = 'new'
        self._rx_closed = True
        self._radio_open = False

    @staticmethod
    def current():
        """Return the open/unreleased session, or None; never touches hardware."""
        with _guard:
            return _active

    def __enter__(self):
        global _active
        with _guard:
            if self.confirmed is not True:
                raise PermissionError('Hardware access is disabled. Confirm the static B2 '
                                      'boot and hardware authorization before opening Board.')
            if _active is not None:
                raise RuntimeError('An unreleased Board session exists. Use '
                                   'Board.current() and close it before opening another.')
            _active = self
            self.state = 'opening'
            self.rx = self.radio = self.tuner = None
            self._rx_closed, self._radio_open = True, False
            try:
                # HWH and live identity are validated before Radio is opened.
                self.rx = _dma_module().DmaReceiver.from_static_hwh(self.hwh)
                self._rx_closed = False
                status = self.rx.status()
                if status['run'] or status['dma']['enabled'] or status['dma']['busy']:
                    raise RuntimeError('B2 is active; stop its owner first. No takeover performed.')
                if status['dma']['base'] or status['dma']['fault']:
                    from isdb_dma import DmaError
                    raise DmaError('已有 DDR 绑定或未处理的 DMA 故障，请由原会话处理后再试')
                self.radio = Radio(**self.radio_kwargs)
                self.radio.__enter__()
                self._radio_open = True
                # The driver rechecks stopped/idle ownership and refuses any
                # queued records; opening a session never discards old data.
                self.rx.allocate_buffer()
                self.tuner = Tuner(self.radio, self.rx)
                self.state = 'open'
                return self.tuner
            except BaseException as error:
                try:
                    self.close()
                except BaseException as cleanup_error:
                    raise BoardCleanupError(error, cleanup_error) from cleanup_error
                raise

    def close(self, timeout=2.0):
        """Release DMA before restoring RF. Failures retain ownership for retry.

        A DMA timeout leaves the allocation, RF lock and this Board pinned.
        After fixing the hardware condition, retry this same method; do not
        restart the kernel, free the buffer or reconfigure the FPGA.
        """
        global _active
        with _guard:
            if self.state in ('new', 'closed'):
                return
            if _active is not self:
                raise RuntimeError('Board session ownership changed')
            try:
                if not self._rx_closed:
                    self.rx.close(timeout=timeout)
                    self._rx_closed = True
                if self._radio_open:
                    self.radio.close(keep_on_error=True)
                    self._radio_open = False
            except BaseException:
                self.state = 'close_failed'
                raise
            self.state = 'closed'
            _active = None

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.close()
        except BaseException as cleanup_error:
            if exc is not None:
                raise BoardCleanupError(exc, cleanup_error) from cleanup_error
            raise
        return False
