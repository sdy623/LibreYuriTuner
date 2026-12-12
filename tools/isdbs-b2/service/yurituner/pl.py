"""One offline teaching model for the B2b TC8PSK acquisition survey.

See cfo/b2_coarse_cfo.sv and cfo/make_roms.py. This model uses float
arithmetic; it does not simulate the LUT, fixed-point FFT or clock cycles.
"""
from dataclasses import dataclass
from math import isfinite
import numpy as np

FS_HZ = 40_000_000
N = 4096
DECIMATION = 8
POWER = 8
BIN_HZ = FS_HZ / (N * DECIMATION * POWER)
GATE = 24


def training_iq(offset_hz, *, noise_rms=0.05):
    """Ideal random 8-PSK phases, one per sample, plus complex noise."""
    if not isfinite(offset_hz) or abs(offset_hz) >= N * BIN_HZ / 2:
        raise ValueError("Use an offset strictly inside the ±312.5 kHz survey span")
    if not isfinite(noise_rms) or noise_rms < 0:
        raise ValueError("Expected a finite, nonnegative noise RMS")
    rng = np.random.default_rng(151)
    n = np.arange(N * DECIMATION)
    turns = rng.integers(POWER, size=n.size) / POWER + n * offset_hz / FS_HZ
    noise = rng.normal(size=n.size) + 1j * rng.normal(size=n.size)
    return np.exp(2j * np.pi * turns) + noise_rms * noise / np.sqrt(2)


@dataclass(frozen=True)
class Survey:
    signed_bin: int
    peak_ratio: float
    relative_power: np.ndarray

    @property
    def step_q32(self):
        """Signed frequency word, turns per input sample scaled by 2**32."""
        return self.signed_bin << 14 if self.peak_ratio > GATE else 0

    @property
    def estimate_hz(self):
        return self.step_q32 * FS_HZ / (1 << 32)

    def _repr_html_(self):
        # Keep the strongest bin of each eight-bin group when drawing the trace.
        values = self.relative_power.reshape(-1, 8).max(axis=1)
        db = 10 * np.log10(np.maximum(values, 0.01))
        x = np.arange(len(db)) * (584 / len(db)) + 52
        y = 168 - (np.clip(db, -20, 40) + 20) * 2.25
        points = " ".join(f"{u:.1f},{v:.1f}" for u,v in zip(x,y))
        threshold = 168 - (10*np.log10(GATE)+20) * 2.25
        verdict = "Correction" if self.step_q32 else "Bypass"
        ticks = "".join(
            f'<line x1="52" y1="{pos}" x2="636" y2="{pos}" stroke="#c9dbdf"/>'
            f'<text x="44" y="{pos+4}" text-anchor="end">{tick}</text>'
            for tick, pos in ((40,33), (20,78), (0,123), (-20,168)))
        labels = "".join(
            f'<text x="{x}" y="188" text-anchor="middle">{tick}</text>'
            for tick,x in (("-300",64),("-150",204),("0",344),("+150",484),("+300",624)))
        return (
            '<section style="max-width:910px;background:#f4f9fa;border-left:4px solid #16776d;'
            'color:#14384c;padding:14px;font:14px/1.5 system-ui,sans-serif">'
            '<strong>Coarse carrier survey</strong> &nbsp; / &nbsp; Floating-point model'
            '<div style="display:flex;flex-wrap:wrap;gap:18px;margin:6px 0">'
            f'<span>Signed bin <b>{self.signed_bin:+d}</b></span>'
            f'<span>Peak / mean <b>{self.peak_ratio:,.1f}×</b></span>'
            f'<span>{verdict} · CFO estimate <b>{self.estimate_hz:+,.2f} Hz</b></span></div>'
            '<div style="overflow:auto"><svg role="img" '
            'aria-label="Eighth-power spectrum in carrier coordinates, with the 24 times mean power gate" '
            'viewBox="0 0 668 222" style="width:100%;min-width:540px;display:block;'
            'font:14px system-ui,sans-serif;fill:#234659">'
            '<text x="52" y="19">Power relative to mean (dB)</text>'
            + ticks + labels +
            f'<line x1="52" y1="{threshold:.1f}" x2="636" y2="{threshold:.1f}" '
            'stroke="#b95a1d" stroke-width="1.5" stroke-dasharray="5 4"/>'
            '<text x="636" y="19" fill="#914412" text-anchor="end">Dashed line: 24× gate</text>'
            f'<polyline points="{points}" stroke="#126b8b" stroke-width="1.6" fill="none"/>'
            '<text x="344" y="213" text-anchor="middle">Carrier offset (kHz)</text>'
            '</svg></div></section>')


def survey(samples):
    """Evaluate one 32,768-sample window at 40 MS/s. No radio access."""
    z = np.asarray(samples, dtype=np.complex128)
    if z.shape != (N * DECIMATION,) or not np.all(np.isfinite(z)):
        raise ValueError("Expected 32,768 finite complex samples")
    scale = np.max(np.abs(z))
    if scale:
        z = z / scale
    groups = (z ** POWER).reshape(N, DECIMATION).sum(axis=1)
    spectrum = np.fft.fft(groups * np.hanning(N+1)[:-1])
    power = np.abs(spectrum)**2
    k = int(np.argmax(power))
    relative = power / power.mean() if power[k] else np.zeros(N)
    signed = k if k < N//2 else k-N
    return Survey(signed, float(relative[k]), np.fft.fftshift(relative))
