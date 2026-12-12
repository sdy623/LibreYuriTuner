"""Passive, bounded complex-IQ instruments for LibreYuriTuner. No radio ownership."""
from base64 import b64encode
from dataclasses import dataclass
from itertools import islice
import json
import math
from pathlib import Path
import struct
import zlib

import numpy as np

_MAX_SAMPLES = 262_144
_DEFAULT = 32_768


def _size(value, name, low=1, high=_MAX_SAMPLES):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer in [{low}, {high}]")
    return value


def _finite(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (float, int, np.number)):
        raise ValueError(f"Invalid {name}")
    x = float(value)
    if not math.isfinite(x) or (positive and x <= 0):
        raise ValueError(f"Invalid {name}")
    return x


@dataclass(frozen=True)
class IQ:
    """One snapshot in units of digital full scale; start counts complex pairs."""
    samples: np.ndarray
    sample_rate_hz: float
    center_hz: float
    full_scale: float
    start: int
    source: str

    def analyze(self, nfft=1024, window="hann"):
        """Two-sided linear PSD per Hz, no DC removal, no zero padding or overlap."""
        _size(nfft, "nfft", 64, 8192)
        if nfft & (nfft - 1) or len(self.samples) % nfft:
            raise ValueError("nfft must be a power of two dividing the block length")
        if window not in ("hann", "rect"):
            raise ValueError("window must be 'hann' or 'rect'")
        # Same symmetric Hann and scale as the original SignalLab.psd.
        w = np.hanning(nfft) if window == "hann" else np.ones(nfft)
        fs = self.sample_rate_hz
        x = self.samples.reshape(-1, nfft)
        fft = np.fft.fft(x * w, axis=1)
        power = np.abs(fft) ** 2 / (fs * np.dot(w, w))
        waterfall = np.fft.fftshift(power, axes=1)
        freq = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / fs))
        enbw = fs * np.dot(w, w) / w.sum() ** 2
        return Analysis(self, window, freq, waterfall, waterfall.mean(axis=0), float(enbw))


def _snapshot(samples, sample_rate_hz, center_hz, full_scale, start, source):
    fs = _finite(sample_rate_hz, "sample_rate_hz", positive=True)
    fc = _finite(center_hz, "center_hz")
    scale = _finite(full_scale, "full_scale", positive=True)
    data = np.asarray(samples)
    if data.ndim != 1 or not np.iscomplexobj(data):
        raise ValueError("Expected one complex vector, I + 1j*Q")
    _size(len(data), "sample count")
    # A producer may reuse the input buffer as soon as this call returns.
    normalized = data.astype(np.complex64, copy=True)
    normalized /= scale
    if not np.isfinite(normalized).all():
        raise ValueError("Non-finite IQ samples")
    normalized.setflags(write=False)
    return IQ(normalized, fs, fc, scale, start, source)


def from_iq(samples, sample_rate_hz, center_hz=0, full_scale=1):
    """Copy a bounded array supplied by its current owner; never opens IIO or DMA."""
    return _snapshot(samples, sample_rate_hz, center_hz, full_scale, 0, "array")


def frames(source, sample_rate_hz, center_hz=0, full_scale=1, *, limit=3):
    """Copy only caller-supplied snapshots. The producer owns timeouts and cleanup."""
    for samples in islice(source, _size(limit, "limit", 1, 1024)):
        yield from_iq(samples, sample_rate_hz, center_hz, full_scale)


def demo():
    """Repeatable synthetic lesson: a +5 MHz tone and a weaker upward sweep."""
    fs = 40_000_000
    t = np.arange(_DEFAULT) / fs
    phase = -14e6 * t + 0.5 * 11e6 * t**2 / (_DEFAULT / fs)
    rng = np.random.default_rng(151)
    noise = rng.normal(size=(2, _DEFAULT))
    z = (0.55 * np.exp(2j * np.pi * 5e6 * t) + 0.17 * np.exp(2j * np.pi * phase)
         + 0.018 * (noise[0] + 1j * noise[1]))
    return _snapshot(z, fs, 0, 1, 0, "demo")


def load(path, *, start=0, count=_DEFAULT):
    """Read exactly count complex samples from a single-capture ci16_le SigMF pair."""
    return next(blocks(path, start=start, count=count, limit=1))


def blocks(path, *, start=0, count=_DEFAULT, limit=3):
    """Replay a bounded set of adjacent file windows; no assertion of ADC continuity."""
    _size(count, "count")
    _size(limit, "limit", 1, 1024)
    path = Path(path)
    if path.suffix not in (".sigmf-data", ".sigmf-meta"):
        raise ValueError("Expected a .sigmf-data or .sigmf-meta path")
    path = path.with_suffix(".sigmf-data")
    meta = json.loads(path.with_suffix(".sigmf-meta").read_text(encoding="utf-8"))
    g, captures = meta.get("global", {}), meta.get("captures", [])
    if (g.get("core:datatype") != "ci16_le" or g.get("core:num_channels", 1) != 1
            or g.get("core:offset", 0) or g.get("core:trailing_bytes", 0)
            or len(captures) != 1 or captures[0].get("core:sample_start") != 0
            or captures[0].get("core:header_bytes", 0)):
        raise ValueError("Expected headerless, single-channel, single-capture ci16_le starting at 0")
    fs = _finite(g.get("core:sample_rate"), "core:sample_rate", positive=True)
    fc = _finite(captures[0].get("core:frequency"), "core:frequency")
    scale = _finite(g.get("isdb:full_scale", 32768), "full_scale", positive=True)
    pairs, tail = divmod(path.stat().st_size, 4)
    if tail or g.get("isdb:sample_pairs", pairs) != pairs:
        raise ValueError("Incomplete I/Q pair or mismatched isdb:sample_pairs")
    _size(start, "start", 0, pairs)
    if start + limit * count > pairs:
        raise ValueError("Requested blocks extend beyond the recording")
    with path.open("rb") as data:
        data.seek(4 * start)
        for index in range(limit):
            raw = data.read(4 * count)
            if len(raw) != 4 * count:
                raise EOFError("Recording ended during read")
            lanes = np.frombuffer(raw, dtype="<i2").reshape(-1, 2)
            z = lanes[:, 0] + np.complex64(1j) * lanes[:, 1]
            yield _snapshot(z, fs, fc, scale, start + index * count, "sigmf")


@dataclass(frozen=True)
class Analysis:
    """Arrays remain linear (FS²/Hz) and indexed by signed frequency offset."""
    iq: IQ
    window: str
    freq_hz: np.ndarray
    waterfall: np.ndarray
    psd: np.ndarray
    enbw_hz: float

    @property
    def bin_hz(self):
        return self.iq.sample_rate_hz / self.psd.size

    @property
    def peak_offset_hz(self):
        if not self.psd.any():
            return None
        return float(self.freq_hz[self.psd.argmax()])

    @property
    def rms_dbfs(self):
        power = np.mean(np.abs(self.iq.samples.astype(np.complex128)) ** 2)
        return 10 * math.log10(power) if power else -math.inf

    def panel(self, lang="zh"):
        """Return a self-contained Jupyter display; no JavaScript, network or widgets."""
        if lang not in ("zh", "en"):
            raise ValueError("lang must be 'zh' or 'en'")
        return _Panel(_html(self, lang))


@dataclass(frozen=True)
class _Panel:
    html: str

    def _repr_html_(self):
        return self.html


_COLORS = ("0b213a", "274987", "088599", "4ec8b0", "fbe483")


def _waterfall(power, low, high):
    """Small indexed PNG instead of thousands of DOM nodes on the PS."""
    height, width = power.shape
    sx, sy = max(1, width // 512), math.ceil(height / 64)
    cells = power.reshape(height, width // sx, sx).max(axis=2)
    cells = np.maximum.reduceat(cells, np.arange(0, height, sy), axis=0)
    db = 10 * np.log10(np.maximum(cells, 1e-30))
    index = np.clip((db - low) * 255 / (high - low), 0, 255).astype("u1")
    stops = np.array([list(bytes.fromhex(c)) for c in _COLORS])
    colors = np.array([np.interp(np.arange(256), np.linspace(0, 255, len(stops)), channel)
                       for channel in stops.T], dtype="u1").T

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    h, w = index.shape
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0))
           + chunk(b"PLTE", colors.tobytes())
           + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + row.tobytes() for row in index)))
           + chunk(b"IEND", b""))
    return b64encode(png).decode("ascii")


def _html(a, lang):
    def tr(zh, en):
        return zh if lang == "zh" else en

    iq = a.iq
    n = len(iq.samples)
    rows, bins = a.waterfall.shape
    duration = n * 1e6 / iq.sample_rate_hz
    peak = a.peak_offset_hz
    source = {"demo": tr("合成教学信号", "Synthetic lesson"),
              "sigmf": tr("SigMF 文件回放", "SigMF file replay"),
              "array": tr("外部复数数组", "Provided IQ array")}[iq.source]
    metrics = [(tr("复数有效值", "Complex RMS"), f"{a.rms_dbfs:.2f} dBFS"),
               (tr("最强谱线偏移", "Peak bin offset"), "—" if peak is None else f"{peak/1e6:+.5g} MHz"),
               (tr("频率格宽", "Bin spacing"), f"{a.bin_hz/1e3:.4g} kHz"),
               (tr("等效噪声带宽", "Noise bandwidth"), f"{a.enbw_hz/1e3:.4g} kHz")]
    readout = "".join(
        f'<div style="flex:1 1 133px">{label}<br><b style="color:#12324a;font-size:18px">{value}</b></div>'
        for label, value in metrics)
    svg = []

    def text(x, y, label, anchor="start", bold=False, color="#345265"):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{color}" '
                   f'font-weight="{650 if bold else 400}">{label}</text>')

    left, width = 64, 650

    def grid(top, height, low, high):
        for p in np.linspace(0, 1, 5):
            x = left + width * p
            svg.append(f'<path stroke="#d3e2e6" d="M{x},{top}v{height}"/>')
        for p in (0, .5, 1):
            y = top + p * height
            text(left - 9, y + 4, f"{high - (high-low)*p:.4g}", "end")
            svg.append(f'<path stroke="#bed1db" d="M{left},{y}h{width}"/>')

    def line(values, top, height, low, high, color, *, dash=False, endpoint=True):
        x = np.linspace(left, left + width, len(values), endpoint=endpoint)
        y = top + height * (1 - np.clip((values - low) / (high - low), 0, 1))
        pairs = " ".join(f"{u:.1f},{v:.1f}" for u, v in zip(x, y))
        svg.append(f'<polyline points="{pairs}" stroke="{color}" stroke-width="1.8" '
                   f'fill="none" stroke-dasharray="{"5 3" if dash else "none"}"/>')

    trace = iq.samples[:49]
    v = max(abs(trace.real).max(), abs(trace.imag).max())
    bound = 2 ** math.ceil(math.log2(float(v))) if v else 1
    text(left, 19, tr("01   复采样 · 幅度 / 满量程", "01   Quadrature · amplitude / FS"), bold=True)
    text(490, 19, tr("I  同相 ━━", "I  in-phase ━━"), "end", True, "#007669")
    text(700, 19, tr("Q  正交 ┅┅", "Q  quadrature ┅┅"), "end", True, "#b64c20")
    grid(33, 74, -bound, bound)
    line(trace.real, 33, 74, -bound, bound, "#007669")
    line(trace.imag, 33, 74, -bound, bound, "#b64c20", dash=True)
    for p in np.linspace(0, 1, 5):
        text(left + p * width, 126, f"{48 * p * 1e6 / iq.sample_rate_hz:.4g}", "middle")
    text(389, 144, tr("相对时间 / µs", "Elapsed time / µs"), "middle")

    db = 10 * np.log10(np.maximum(a.psd, 1e-30))
    high = math.ceil(float(db.max()) / 5) * 5 + 5 if peak is not None else -60
    span = 10 * math.ceil((high - float(np.percentile(db, 1)) + 3) / 10)
    low = high - min(90, max(30, span))
    text(left, 170, tr("02   双边功率谱密度", "02   Two-sided PSD") + " · dBFS/Hz", bold=True)
    text(714, 170, f"{a.window.upper()}   ·   {bins:,} FFT   ×   {rows}", "end")
    grid(184, 108, low, high)
    line(db.reshape(-1, max(1, bins // 1024)).max(axis=1), 184, 108, low, high, "#086d8a",
         endpoint=False)
    text(left, 326, tr("03   瀑布 · 时间向下 / µs", "03   Waterfall · time ↓ / µs"), bold=True)
    text(488, 326, f"{low}", "end")
    for i, c in enumerate(_COLORS):
        svg.append(f'<rect x="{498+20*i}" y="315" width="20" height="11" fill="#{c}"/>')
    text(608, 326, f"{high} dBFS/Hz")
    encoded = _waterfall(a.waterfall, low, high)
    svg.append(f'<image x="{left}" y="338" width="{width}" height="116" '
               f'preserveAspectRatio="none" style="image-rendering:pixelated" href="data:image/png;base64,{encoded}"/>')
    for p in (0, .5, 1):
        text(left - 9, 342 + p * 116, f"{p * duration:.4g}", "end")
    for p in np.linspace(0, 1, 5):
        text(left + p * width, 473, f"{(p - .5) * iq.sample_rate_hz/1e6:.4g}", "middle")
    text(389, 494, tr("相对中心频率 / MHz", "Offset from center / MHz"), "middle")

    if iq.source == "demo":
        tip = tr("亮竖线是 +5 MHz 单音。另一条斜线从 −14 扫到 −3 MHz。把 Q 反号后，两条线会移到哪里？",
                 "Find the +5 MHz tone and the sweep from −14 to −3 MHz. Where would they move if you inverted Q?")
    else:
        tip = tr("最强谱线不是宽带信号的载波频偏。dBFS 只表示数字电平；文件或数组不能证明 ADC 连续性。",
                 "The peak bin is not wideband CFO. dBFS is digital level only. Samples alone cannot prove ADC continuity.")
    center = tr("中心", "Center")
    return (f'<div lang="{lang}" style="background:#f5fafb;border:1px solid #c8dbe1;border-radius:12px;'
            'padding:14px 18px;font:14px/1.5 system-ui,sans-serif;color:#47637a;font-variant-numeric:tabular-nums">'
            f'<strong style="color:#12324a;font-size:16px">I/Q   ·   {source}</strong>'
            f'<div>{center} {iq.center_hz/1e6:.6f} MHz　·　{iq.sample_rate_hz/1e6:g} MS/s　·　'
            f'#{iq.start:,} + {n:,}　·　{duration:g} µs</div>'
            f'<div style="display:flex;flex-wrap:wrap;gap:8px;margin:10px 0">{readout}</div>'
            f'<div style="overflow-x:auto"><svg role="img" aria-label="I/Q · PSD · {source}" '
            'viewBox="0 0 762 505" style="width:100%;min-width:580px;display:block;font:14px system-ui,sans-serif">'
            + "".join(svg) + f'</svg></div><div style="border-top:1px solid #c8dbe1;padding-top:9px">{tip}</div></div>')
