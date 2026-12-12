"""LibreYuriTuner • GEO geometry and passive STATUS v1 meter. No hardware I/O."""

from dataclasses import dataclass
from html import escape
from math import atan2, cos, degrees, hypot, isfinite, log10, pi, radians, sin, sqrt
from typing import Optional


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _check(name, value, low, high):
    if not _number(value) or not low <= value <= high:
        raise ValueError(f"{name} must be a finite number in [{low}, {high}]")


def if_hz(rf_hz: int, lo_hz: int) -> int:
    """Difference product, integer Hz. A high-side LO reverses the spectrum."""
    if any(type(v) is not int or v <= 0 for v in (rf_hz, lo_hz)) or rf_hz == lo_hz:
        raise ValueError("Use distinct positive integer RF and LO values in Hz")
    return abs(rf_hz - lo_hz)


def dbuv(dbm: float, *, ohms: int) -> float:
    """Calibrated power into a matched load → RMS terminal voltage, dBµV."""
    if not _number(dbm) or ohms not in (50, 75):
        raise ValueError("Use calibrated dBm and the actual 50 or 75 Ω load")
    return dbm + 90 + 10 * log10(ohms)


def field_dbuv_m(dbm: float, *, ohms: int, antenna_factor_db_m: float,
                 loss_db: float, gain_db: float) -> float:
    """Calibrated RF chain only; never pass raw RSSI or unknown wall IF."""
    if not all(map(_number, (antenna_factor_db_m, loss_db, gain_db))) or min(loss_db, gain_db) < 0:
        raise ValueError("Use a finite antenna factor and nonnegative loss and gain")
    return dbuv(dbm, ohms=ohms) + antenna_factor_db_m + loss_db - gain_db


def _panel(title, drawing, values, note):
    """Static, scoped inline HTML for Notebook 6 and display_id updates."""
    items = "".join(
        '<div style="flex:1 1 128px;padding:4px 0;color:#47637a">'
        f'{escape(label)}<br><b style="color:#12324a;font-size:19px;white-space:nowrap">'
        f'{escape(value)}</b></div>' for label, value in values
    )
    return (
        '<div style="border:1px solid #c8dbe1;border-radius:12px;background:#f5fafb;'
        'color:#153c54;padding:15px 19px;max-width:810px;font:14px/1.5 system-ui,sans-serif;'
        'font-variant-numeric:tabular-nums;margin:6px 0">'
        f'<strong style="font-size:16px">{escape(title)}</strong>'
        '<div style="display:flex;align-items:center;gap:18px;flex-wrap:wrap;margin:7px 0">'
        f'{drawing}<div style="flex:1 1 270px;display:flex;flex-wrap:wrap;column-gap:14px">'
        f'{items}</div></div><div style="border-top:1px solid #c8dbe1;padding-top:9px">'
        f'{escape(note)}</div></div>'
    )


@dataclass(frozen=True)
class _Panel:
    markup: str

    def _repr_html_(self):
        return self.markup


class _Localized:
    """Explicit locale for a lesson, bilingual display for existing clients."""
    def panel(self, lang="en"):
        if lang not in ("zh", "en"):
            raise ValueError("lang must be zh or en")
        return _Panel(self._render(lang))

    def _repr_html_(self):
        return self._render(None)


def _label(lang, zh, en):
    if lang is None:
        return zh + " / " + en
    return zh if lang == "zh" else en


def _angle(value):
    return "—" if value is None else f"{value:.1f}°"


@dataclass(frozen=True)
class Pointing(_Localized):
    satellite_deg: float
    azimuth_deg: Optional[float]
    elevation_deg: float
    range_km: float
    magnetic_deg: Optional[float]

    @property
    def visible(self):
        """Above the local horizontal plane, without terrain or refraction."""
        return self.elevation_deg > 0

    def free_space_loss_db(self, rf_hz: float) -> float:
        """Ideal isotropic path loss at the downlink RF, not the LNB output."""
        if not self.visible or not _number(rf_hz) or rf_hz <= 0:
            raise ValueError("Require positive RF in Hz and an above-horizon path")
        return 20 * log10(4 * pi * self.range_km * 1000 * rf_hz / 299_792_458)

    def free_space_field_dbuv_m(self, *, eirp_dbw: float) -> float:
        """Predicted vector RMS field from directional carrier EIRP (dBW)."""
        if not self.visible or not _number(eirp_dbw):
            raise ValueError("Require finite EIRP in dBW and an above-horizon path")
        return 120 + 10 * log10(30) + eirp_dbw - 20 * log10(self.range_km * 1000)

    def _render(self, lang):
        def label(zh, en):
            return _label(lang, zh, en)

        north = label("真北", "True north")
        compass = (
            f'<svg role="img" aria-label="{north}" width="146" height="146" '
            'viewBox="-72 -72 144 144" style="font:12px sans-serif;fill:#153c54">'
            '<circle r="50" fill="#e1eff3" stroke="#9ebec7"/>'
            '<path d="M-50 0H50 M0 -50V50" stroke="#90b4c1" stroke-dasharray="3 3"/>'
            '<g text-anchor="middle"><text y="-56">N</text><text y="65">S</text>'
            '<text x="-61" y="4">W</text><text x="61" y="4">E</text></g>'
        )
        if self.visible and self.azimuth_deg is not None:
            compass += (f'<g transform="rotate({self.azimuth_deg:.3f})">'
                        '<path d="M0 -49L-9 -24L0 -29L9 -24Z M-2 -32H2V0H-2Z" fill="#007965"/>'
                        '<circle r="4" fill="#153c54"/></g>')
        orbit = f"{abs(self.satellite_deg):g}°{'E' if self.satellite_deg >= 0 else 'W'}"
        note = (label("几何视线，未计遮挡。磁偏角东正。",
                      "Geometric line of sight. Obstructions are not modelled. East declination is positive.")
                if self.visible else label("不在当地水平面以上。", "At or below the local horizon."))
        title = label("天线指向", "Dish pointing")
        return _panel(f"GEO · {orbit}    {title}", compass + "</svg>", [
            (label("方位", "True azimuth"), _angle(self.azimuth_deg)),
            (label("仰角", "Elevation"), _angle(self.elevation_deg)),
            (label("斜距", "Slant range"), f"{self.range_km:,.1f} km"),
            (label("磁方位", "Magnetic az."), _angle(self.magnetic_deg)),
        ], note)


def pointing(latitude_deg: float, longitude_deg: float, satellite_deg: float, *,
             height_m: float = 0, declination_deg: Optional[float] = None) -> Pointing:
    """WGS84 site (north/east positive, ellipsoidal height); ideal equatorial GEO."""
    _check("latitude_deg", latitude_deg, -90, 90)
    _check("longitude_deg", longitude_deg, -180, 180)
    _check("satellite_deg", satellite_deg, -180, 180)
    _check("height_m", height_m, -1000, 10000)
    if declination_deg is not None:
        _check("declination_deg", declination_deg, -180, 180)

    # Rotate ECEF into the site's meridian first. Then project onto local ENU.
    phi, delta = radians(latitude_deg), radians(satellite_deg - longitude_deg)
    f = 1 / 298.257223563
    e2 = f * (2 - f)
    n = 6378.137 / sqrt(1 - e2 * sin(phi)**2)
    h = height_m / 1000
    x = 42164 * cos(delta) - (n + h) * cos(phi)
    z = -(n * (1 - e2) + h) * sin(phi)
    east = 42164 * sin(delta)
    north = z * cos(phi) - x * sin(phi)
    up = z * sin(phi) + x * cos(phi)
    horizontal = hypot(east, north)
    az = mag = None
    if horizontal > 1e-9 and abs(latitude_deg) < 90:
        az = degrees(atan2(east, north)) % 360
        if declination_deg is not None:
            mag = (az - declination_deg) % 360
    return Pointing(satellite_deg, az, degrees(atan2(up, horizontal)), hypot(horizontal, up), mag)


_NOTES = {
    "idle": ("接收未运行", "Receiver inactive"),
    "stale": ("遥测无效或超时", "Invalid or stale telemetry"),
    "scan": ("扫台中，不比较不同载波", "Scanning; no cross-carrier comparison"),
    "wait": ("等待同一会话的下一帧", "Awaiting another snapshot"),
    "unlock": ("未锁定，不能仅凭强度认星", "Unlocked; power alone cannot identify a satellite"),
    "errors": ("区间内有错误，不更新峰值", "Errors in interval; peak held"),
    "no_ts": ("没有新增 TS 包", "No new TS packets"),
    "no_rf": ("无有效 RSSI", "No valid RSSI"),
    "wall": ("仅看墙口接收质量，不指示天线方向", "Fixed IF only; no dish guidance"),
    "peak": ("本次为有效峰值", "Best clean level so far"),
    "below": ("与同次接收的有效峰值比较", "Compared with this session’s clean peak"),
    "mock": ("离线回放，不能测量射频", "Offline replay; no RF measurement"),
}


@dataclass(frozen=True)
class Reading(_Localized):
    source: str
    state: str
    locked: Optional[bool] = None
    rssi_db: Optional[float] = None
    peak_db: Optional[float] = None
    packets: Optional[int] = None
    rs_bad: Optional[int] = None
    tmcc_errors: Optional[int] = None
    drops: Optional[int] = None
    errors: Optional[int] = None
    cc: Optional[int] = None
    tei: Optional[int] = None
    corrected: Optional[int] = None

    @property
    def corrected_ppm(self):
        """Selected TS packets bearing RS-correction tags per million, not BER."""
        if self.packets and self.corrected is not None:
            return 1e6 * self.corrected / self.packets
        return None

    @property
    def vs_peak_db(self):
        if self.rssi_db is not None and self.peak_db is not None:
            return self.rssi_db - self.peak_db
        return None

    def _render(self, lang):
        def label(zh, en):
            return _label(lang, zh, en)

        dish = self.source == "dish"
        title = label("天线寻峰", "Dish peak") if dish else label("固定输入诊断", "Fixed IF")
        if self.state == "mock":
            title = "MOCK · " + title
        lock = {None: "—", False: label("未锁", "No"), True: label("锁定", "Yes")}[self.locked]
        chart = ""
        if dish:
            delta = self.vs_peak_db
            width = 0 if delta is None else max(0, min(140, 140 + delta * 14))
            chart = (
                '<svg width="160" height="56" viewBox="0 0 160 56" style="font:12px sans-serif;fill:#345265">'
                f'<text x="9" y="13">{label("相对峰值", "Peak")} · Δ dB</text>'
                '<rect x="10" y="22" width="140" height="10" rx="5" fill="#ccdde4"/>'
                f'<rect x="10" y="22" width="{width:.1f}" height="10" rx="5" fill="#007965"/>'
                '<text x="8" y="50">−10</text><text x="144" y="50">0</text></svg>'
            )
        values = [
            (label("同步", "Lock"), lock),
            (label("相对强度", "Relative RSSI"), "—" if self.rssi_db is None else f"{self.rssi_db:.2f} dB"),
        ]
        if dish:
            values.append((label("距峰", "Δ peak"), "—" if delta is None else f"{delta:+.2f} dB"))
        ppm = self.corrected_ppm
        values.append((label("RS 纠正", "Corrected") + " · ppm", "—" if ppm is None else f"{ppm:,.1f}"))
        values.extend((name, "—" if v is None else f"{v:,}") for name, v in (
            (label("Δ TS 包", "Δ packets"), self.packets), (label("Δ RS 坏", "Δ bad RS"), self.rs_bad),
            (label("Δ TMCC 错", "Δ TMCC errors"), self.tmcc_errors), (label("Δ D 丢包", "Δ D drops"), self.drops),
            (label("Δ E 异常", "Δ E errors"), self.errors), ("Δ CC", self.cc), ("Δ TEI", self.tei),
        ))
        return _panel(title, chart, values, label(*_NOTES[self.state]))


class PeakMeter:
    """Consume STATUS dictionaries. Peak hold is opt-in for a direct dish."""

    def __init__(self, *, source="wall", max_age_ms=1000):
        if source not in ("wall", "dish"):
            raise ValueError("source must be 'wall' or 'dish'")
        _check("max_age_ms", max_age_ms, 1, 2000)
        self.source, self.max_age_ms = source, max_age_ms
        self.reset()

    def reset(self):
        self._key = self._last = self._peak = self._cycles = None

    def update(self, status: dict) -> Reading:
        """One fresh v1 snapshot. Deltas are per update, not service totals."""
        fpga = status.get("fpga") or {}
        age = fpga.get("age_ms")
        if (status.get("ok") is not True or status.get("version") != 1
                or status.get("backend") not in ("b2", "mock")):
            self.reset()
            raise ValueError("Expected a Receiver Service STATUS v1 snapshot")
        if status.get("state") not in ("acquiring", "playing"):
            self.reset()
            return Reading(self.source, "idle")
        if status.get("scanning"):
            self.reset()
            return Reading(self.source, "scan")
        if (fpga.get("valid") is not True or not _number(age)
                or not 0 <= age <= self.max_age_ms):
            self.reset()
            return Reading(self.source, "stale")

        run, ts = fpga["run"], status.get("transport") or {}
        key = (status["backend"], status["session"], status["actual_if_hz"],
               status["tsid"], fpga["epoch"], fpga["ambiguous_gaps"])
        locked = status["locked"] is True and fpga["flags"] & 3 == 3
        mock = status["backend"] == "mock"
        raw = status["rf"]["rssi_db"]
        # IIO commonly prints unsigned attenuation; the AD9361 RSSI word
        # represents negative dB. Do not add gain again or relabel this dBm.
        level = None
        if (not mock and status.get("signal_kind") == "iio_rssi_db"
                and _number(raw) and 0 < abs(raw) < 128):
            level = -abs(raw)
        counts = (ts.get("packets"), run["rs_bad"], run["tmcc_errors"], run["d"],
                  run["e"], ts.get("cc"), ts.get("tei"), ts.get("rs_corrected_packets"))
        if key != self._key or (self._last and any(
                x is not None and y is not None and x < y for x, y in zip(counts, self._last))):
            self.reset()
        # Transport may advance between two identical worker samples. Wait
        # for a new hardware tick before comparing RF with packet deltas.
        if locked and self._cycles == run["cycles"]:
            return Reading(self.source, "mock" if mock else "wait", locked, level, self._peak)
        self._cycles = run["cycles"] if locked else None
        delta = (None,) * len(counts)
        if self._last:
            delta = tuple(None if x is None or y is None else x - y
                          for x, y in zip(counts, self._last))
        self._key, self._last = key, counts if locked else None

        if mock:
            state = "mock"
        elif not locked:
            self._peak = None
            state = "unlock"
        elif any(delta[1:-1]):
            state = "errors"
        elif None in delta:
            state = "wait"
        elif not delta[0]:
            state = "no_ts"
        elif level is None:
            state = "no_rf"
        elif self.source == "wall":
            state = "wall"
        elif self._peak is None or level >= self._peak:
            self._peak = level
            state = "peak"
        else:
            state = "below"
        return Reading(self.source, state, locked, level, self._peak, *delta)
