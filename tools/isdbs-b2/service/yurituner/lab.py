"""Short, bounded exercises. Importing this module does not connect to a receiver."""
from html import escape
from struct import pack
from time import monotonic, sleep
from .client import Tuner
from .transport import Transport, psi
from .dish import PeakMeter


def training_stream(groups=16):
    """Synthetic 128-packet groups, 16 ms per group. No audio or picture data."""
    if not isinstance(groups, int) or not 1 <= groups <= 512:
        raise ValueError("groups must be in 1..512")
    pat = psi.section(0, 0x4010, 0, pack(">HH", 151, 0xf000))
    pmt = psi.section(2, 151, 0, pack(">HHBHHBHH", 0xe100, 0xf000,
                                          2, 0xe100, 0xf000, 15, 0xe101, 0xf000))
    cc = [0, 0]
    for i in range(groups):
        data = bytearray(psi.packetize(0, pat, i % 16)[0])
        data.extend(psi.packetize(4096, pmt, i % 16)[0])
        for k in range(126):
            audio = int(k % 6 == 5)
            head = bytes([0x47, 1, audio, (0x30 if k == 0 else 0x10) | cc[audio]])
            if k == 0:
                base = i * 1440  # 90 kHz reference
                head += bytes([7, 0x10]) + ((base << 15) | 0x7e00).to_bytes(6, "big")
            data.extend(head.ljust(188, b"\xff"))
            cc[audio] = (cc[audio] + 1) % 16
        yield bytes(data)


def receive(*, if_hz, tsid, sid, packets=8192, port=21520, backend="mock",
            confirm_rf=False, on_block=None, live_lang=None, on_snapshot=None, seconds=None):
    """Exclusive TS probe. A time budget replaces the packet limit at batch boundaries."""
    if backend not in ("mock", "b2") or (backend == "b2" and confirm_rf is not True):
        raise ValueError("Use mock or explicitly confirm RF for the b2 backend")
    if not isinstance(packets, int) or not 1 <= packets <= 131072:
        raise ValueError("Use 1..131072 packets; use Tuner.batches for long captures")
    if seconds is not None and (type(seconds) not in (float, int) or not 1 <= seconds <= 60):
        raise ValueError("Use 1..60 seconds")
    if live_lang is not None:
        if live_lang not in ("zh", "en"):
            raise ValueError("live_lang must be zh, en or None")
        from IPython.display import display
    handle, due = None, 0
    audit = Transport(sid)
    with Tuner(port) as tv:
        initial = tv.status()
        if initial["backend"] != backend or initial["state"] != "idle":
            raise RuntimeError("Unexpected backend or busy receiver; use watch() for STATUS only")
        selected = tv.tune(if_hz=if_hz, tsid=tsid, sid=sid)
        start = monotonic()

        def timed_blocks():
            while True:
                yield tv.read_packets(2048)
                if monotonic() - start >= seconds:
                    break

        for block in (timed_blocks() if seconds is not None else tv.batches(packets)):
            audit.feed(block)
            if on_block is not None:
                on_block(block)
            if (live_lang or on_snapshot) and monotonic() >= due:
                snapshot = tv.status()
                if on_snapshot:
                    on_snapshot(snapshot, audit.report(), monotonic() - start)
                if live_lang:
                    view = dashboard(snapshot, lang=live_lang)
                    if handle is None:
                        handle = display(view, display_id=True)
                    else:
                        handle.update(view)
                due = monotonic() + 0.5
        live = tv.status()
        elapsed = monotonic() - start
        tv.stop()
        end = tv.status()
    if not end["drained"] or end["state"] != "idle":
        raise RuntimeError("Receiver not drained; inspect STATUS before another capture")
    if handle is not None:
        handle.update(dashboard(live, lang=live_lang))
    return dict(channel=selected, live=live, ts=audit.report(), stopped=end, elapsed_s=elapsed)


def watch(*, port=21520, source="wall", count=20, interval=0.5, lang=None):
    """Yield live meter samples using STATUS only. Never open a second TS stream."""
    if not isinstance(count, int) or not 1 <= count <= 3600 or not .25 <= interval <= 10:
        raise ValueError("Use 1..3600 readings, 0.25..10 seconds apart")
    if lang not in (None, "en", "zh"):
        raise ValueError("lang must be zh or en")
    meter = PeakMeter(source=source)
    # Only hold the control connection around the request; a stopped cell
    # must not leave a socket attached to someone else's session.
    for n in range(count):
        if n:
            sleep(interval)
        with Tuner(port) as tv:
            reading = meter.update(tv.status())
        yield reading if lang is None else reading.panel(lang=lang)


def refresh(readings):
    """One output area, no browser extension or widget server required."""
    from IPython.display import display
    handle = None
    for item in readings:
        if handle is None:
            handle = display(item, display_id=True)
        else:
            handle.update(item)


class _View:
    def __init__(self, markup):
        self.markup = markup

    def _repr_html_(self):
        return self.markup


def dashboard(status, lang="zh"):
    """Service totals for ONE tune. No computed dBm, no per-packet HTML."""
    zh = lang == "zh"
    run = status["fpga"].get("run") or {}
    ts = status.get("transport") or {}
    rows = [
        ("锁定" if zh else "Lock", "LOCK" if status["locked"] else "—"),
        ("FPGA D / E", f"{run.get('d', '—')} / {run.get('e', '—')}"),
        ("TMCC / RS", f"{run.get('tmcc_errors', '—')} / {run.get('rs_bad', '—')}"),
        ("CC / TEI", f"{ts.get('cc', '—')} / {ts.get('tei', '—')}"),
        ("TCP · bytes", f"{status['stream']['payload_bytes_sent']:,}"),
    ]
    values = "".join('<div style="padding:10px 20px 4px 0"><small>'+name+
        '</small><br><b style="font:600 19px monospace">'+escape(value)+'</b></div>'
        for name, value in rows)
    tag = " · ".join(str(status[k]) for k in ("backend", "state", "session"))
    return _View('<div style="padding:16px 22px;background:#edf5fa;color:#153b53;'
                 'border-left:5px solid #007d76">LibreYuriTuner　/　'+escape(tag)+
                 '<div style="display:flex;flex-wrap:wrap">'+values+'</div></div>')
