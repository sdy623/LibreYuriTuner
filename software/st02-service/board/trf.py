"""Receive-only AD936x tuning for the static LibreSDR B2 ISDB-S design.

The caller must stop B2 before *every* tune and close B2 before leaving Radio.
Only one IIO user may run: the advisory lock covers cooperating Radio instances,
not arbitrary IIO clients. No FPGA download, TX write, LNB voltage or tone occurs.
Requires Python 3.8, Linux IIO sysfs and the image's iio_readdev executable.
"""

import math
import re
import struct
import subprocess
import time
from pathlib import Path


SAMPLE_RATE_HZ = 8_126_983
PRIME_SAMPLES = 4096
PHY_NAME = "ad9361-phy"
RX_NAME = "cf-ad9361-lpc"
TX_NAME = "cf-ad9361-dds-core-lpc"


class RadioError(RuntimeError):
    """An unsafe state, unsupported driver or failed RX configuration."""


class _Sysfs:
    """Small transport boundary; tests substitute a local filesystem backend."""

    def __init__(self, root="/sys/bus/iio/devices",
                 executable="/usr/local/bin/iio_readdev",
                 lock_path="/run/lock/libreyuridtv-rf.lock"):
        self.root = Path(root)
        self.executable = executable
        self.lock_path = lock_path
        self.lock_file = None

    def lock(self):
        import fcntl  # Delayed so offline tests can also run on Windows.
        import os
        import stat
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open(self.lock_path, flags)
        except FileNotFoundError:
            fd = os.open(self.lock_path, flags | os.O_CREAT | os.O_EXCL, 0o666)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise RadioError("RF lock must be a regular file")
            self.lock_file = os.fdopen(fd, "r")
        except BaseException:
            os.close(fd)
            raise
        try:
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.lock_file.close()
            self.lock_file = None
            raise RadioError("Another Radio session owns the receiver")

    def unlock(self):
        if self.lock_file is not None:
            self.lock_file.close()
            self.lock_file = None

    def device(self, name):
        matches = [p for p in self.root.glob("iio:device*")
                   if (p / "name").is_file() and self.read(p / "name") == name]
        if len(matches) != 1:
            raise RadioError("Expected one IIO device %s, found %d" % (name, len(matches)))
        return matches[0]

    @staticmethod
    def read(path):
        return path.read_text(encoding="ascii").strip()

    @staticmethod
    def write(path, value):
        # No shell, generic register access or TX attribute setter.
        path.write_text(str(value) + "\n", encoding="ascii")

    def prime(self):
        command = [self.executable, "-u", "local:", "-T", "3000",
                   "-b", str(PRIME_SAMPLES), "-s", str(PRIME_SAMPLES),
                   RX_NAME, "voltage0", "voltage1"]
        result = subprocess.run(command, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=5.0, check=False)
        if result.returncode:
            detail = result.stderr.decode("utf-8", "replace").strip()
            raise RadioError("IIO warm start failed (%d): %s" % (result.returncode, detail))
        if len(result.stdout) != PRIME_SAMPLES * 4:
            raise RadioError("IIO warm start returned %d bytes, expected %d" %
                             (len(result.stdout), PRIME_SAMPLES * 4))
        return result.stdout


def iq_summary(raw, widths):
    """Signed, right-aligned IIO lanes; report counts, not calibrated power."""
    words = struct.unpack('<%dH' % (len(raw)//2), raw)
    summary = {}
    for index, bits in enumerate(widths):
        sign = 1 << (bits - 1)
        values = [((v & (2*sign-1)) ^ sign)-sign for v in words[index::2]]
        summary['IQ'[index]] = dict(bits=bits, low=min(values), high=max(values),
            dc=round(sum(values)/len(values), 3),
            rms=round(math.sqrt(sum(v*v for v in values)/len(values)), 3),
            rails=sum(v in (-sign, sign-1) for v in values),trace=values[:96])
    return summary


def _integer(value, label):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("%s must be an integer in Hz" % label)
    return value


def _number(text):
    value = float(text.split()[0])
    if not math.isfinite(value):
        raise RadioError("Non-finite IIO numeric readback")
    return value


class Radio:
    """Context-managed RF configuration with rollback and a bounded ADC prime.

    ``tune(if_hz)`` accepts the RF connector's IF, *not* satellite downlink Hz,
    transponder number, TS_ID or service_id. B2 uses a fixed 40 MS/s input.
    RF bandwidth defaults to 40 MHz; driver readback must match the request.
    ``gain_db`` is required for manual mode and forbidden for automatic modes.
    ``rf_port=None`` keeps the board's existing RX input selection.

    A 4096-complex-sample IIO capture programs the ADI I/Q scan enable bits.
    It finishes before tune returns; no original IQ DMA remains running. The
    fixed kernel leaves those hardware enable bits set after buffer teardown,
    which the B2 ADC tap needs. Logical scan mask/buffer length are restored.
    """

    def __init__(self, bandwidth_hz=40_000_000, gain_mode="slow_attack",
                 gain_db=None, rf_port=None, settle_s=0.1, _io=None):
        self.bandwidth_hz = _integer(bandwidth_hz, "bandwidth_hz")
        if not 200_000 <= self.bandwidth_hz <= 56_000_000:
            raise ValueError("bandwidth_hz must be between 200000 and 56000000")
        if gain_mode not in ("manual", "slow_attack", "fast_attack", "hybrid"):
            raise ValueError("Unsupported gain_mode")
        if gain_mode == "manual":
            if gain_db is None or isinstance(gain_db, bool) or not math.isfinite(float(gain_db)):
                raise ValueError("Manual mode requires a finite gain_db")
        elif gain_db is not None:
            raise ValueError("gain_db can only be specified with gain_mode='manual'")
        if rf_port is not None and (not isinstance(rf_port, str) or not rf_port.strip()):
            raise ValueError("rf_port must be a nonempty driver port name")
        if not 0 <= settle_s <= 5 or not math.isfinite(settle_s):
            raise ValueError("settle_s must be finite, between 0 and 5 seconds")
        self.gain_mode, self.gain_db = gain_mode, gain_db
        self.rf_port, self.settle_s = rf_port, settle_s
        self.io = _io if _io is not None else _Sysfs()
        self._entered = False
        self._changed = False
        self._failed = False
        self._saved = {}
        self._scan_saved = {}
        self.paths = {}

    def _attribute(self, device, *names):
        for name in names:
            path = device / name
            if path.is_file():
                return path
        raise RadioError("Missing IIO attribute: %s / %s" % (device, " or ".join(names)))

    def _idle(self):
        # A shared sample-clock change can affect TX; require TX inactive too.
        for device in (self.rx, self.tx):
            enabled = self._attribute(device, "buffer/enable")
            if int(self.io.read(enabled)) != 0:
                raise RadioError("IIO buffer is active: %s; stop its owner first" % device)
        queued = self._attribute(self.tx, "buffer/data_available")
        if int(self.io.read(queued)) != 0:
            raise RadioError("TX buffer contains queued data; no RX changes made")
        scales = list(self.tx.glob("out_altvoltage*_scale"))
        if len(scales) < 4:
            raise RadioError("Cannot verify all TX DDS scales")
        if any(_number(self.io.read(p)) != 0.0 for p in scales):
            raise RadioError("TX DDS is active; stop its owner first (no TX writes performed)")

    def __enter__(self):
        if self._entered:
            raise RadioError("Radio is already open")
        self.io.lock()
        try:
            self.phy = self.io.device(PHY_NAME)
            self.rx = self.io.device(RX_NAME)
            self.tx = self.io.device(TX_NAME)
            self._idle()
            self.paths = {
                "if_hz": self._attribute(self.phy, "out_altvoltage0_RX_LO_frequency"),
                "sample_rate_hz": self._attribute(self.phy, "in_voltage_sampling_frequency"),
                "bandwidth_hz": self._attribute(self.phy, "in_voltage_rf_bandwidth"),
                "gain_mode": self._attribute(self.phy, "in_voltage0_gain_control_mode"),
                "gain_db": self._attribute(self.phy, "in_voltage0_hardwaregain"),
                "rf_port": self._attribute(self.phy, "in_voltage0_rf_port_select"),
            }
            self._widths = []
            for index in (0, 1):
                kind = self._attribute(self.rx, "scan_elements/in_voltage%d_type" % index)
                match = re.fullmatch(r"le:[sS](12|16)/16>>0", self.io.read(kind))
                if not match:
                    raise RadioError("Unsupported I/Q scan type: %s" % self.io.read(kind))
                self._widths.append(int(match[1]))
            self._saved = {key: self.io.read(path) for key, path in self.paths.items()}
            # IIO prints hardware gain with a trailing "dB"; writes take only
            # the number. An AGC snapshot is informational, not restorable gain.
            self._saved["gain_db"] = str(_number(self._saved["gain_db"]))
            self._scan_saved = self._scan_state()
            for index in (0, 1):
                self._attribute(self.rx, "scan_elements/in_voltage%d_en" % index)
            self._entered = True
            self._changed = self._failed = False
            return self
        except BaseException:
            self.io.unlock()
            raise

    def _scan_state(self):
        paths = list((self.rx / "scan_elements").glob("*_en"))
        paths.append(self._attribute(self.rx, "buffer/length"))
        return {path: self.io.read(path) for path in paths}

    def _set(self, key, value):
        path = self.paths[key]
        if self.io.read(path) != str(value):
            self._changed = True  # Include a driver write which fails part-way.
            self.io.write(path, value)

    def _restore_scan(self, state):
        errors = []
        if int(self.io.read(self.rx / "buffer/enable")) != 0:
            raise RadioError("RX buffer stayed active; not changing its scan configuration")
        for path, value in state.items():
            try:
                if self.io.read(path) != value:
                    self.io.write(path, value)
            except Exception as error:
                errors.append("%s: %s" % (path.name, error))
        if errors:
            raise RadioError("Scan restore failed: " + "; ".join(errors))

    def _check_available(self, path, value):
        available = Path(str(path) + "_available")
        if not available.is_file():
            return
        text = self.io.read(available)
        if text.startswith("["):
            parts = text.strip("[]").split()
            if len(parts) != 3:
                raise RadioError("Unrecognized IIO range: " + text)
            low, step, high = map(float, parts)
            if not low <= value <= high or (step > 0 and abs((value - low) / step - round((value - low) / step)) > 1e-6):
                raise ValueError("Requested value is outside driver range: " + text)
        elif str(value) not in text.split():
            raise ValueError("Requested value is not in driver choices: " + text)

    def _readback(self):
        result = {"if_hz": int(self.io.read(self.paths["if_hz"])),
                  "sample_rate_hz": int(self.io.read(self.paths["sample_rate_hz"])),
                  "bandwidth_hz": int(self.io.read(self.paths["bandwidth_hz"])),
                  "gain_mode": self.io.read(self.paths["gain_mode"]),
                  "gain_db": _number(self.io.read(self.paths["gain_db"])),
                  "rf_port": self.io.read(self.paths["rf_port"])}
        adc = self.rx / "in_voltage_sampling_frequency"
        result["adc_sample_rate_hz"] = int(self.io.read(adc)) if adc.is_file() else None
        return result

    def tune(self, if_hz):
        """Tune connector IF with B2 stopped; return actual settings after priming."""
        if not self._entered or self._failed:
            raise RadioError("Open a new Radio context before tuning")
        _integer(if_hz, "if_hz")
        # Conservative supported RF range; B2's satellite IFs lie well inside.
        if not 70_000_000 <= if_hz <= 6_000_000_000:
            raise ValueError("if_hz must be 70000000..6000000000 at the RF connector")
        self._idle()
        self._check_available(self.paths["if_hz"], if_hz)
        self._check_available(self.paths["bandwidth_hz"], self.bandwidth_hz)
        self._check_available(self.paths["gain_mode"], self.gain_mode)
        if self.rf_port is not None:
            self._check_available(self.paths["rf_port"], self.rf_port)
        scan = self._scan_state()
        try:
            self._set("sample_rate_hz", SAMPLE_RATE_HZ)
            self._set("bandwidth_hz", self.bandwidth_hz)
            if self.rf_port is not None:
                self._set("rf_port", self.rf_port)
            self._set("if_hz", if_hz)
            self._set("gain_mode", self.gain_mode)
            if self.gain_mode == "manual":
                self._set("gain_db", self.gain_db)
            if self.settle_s:
                time.sleep(self.settle_s)
            result = self._readback()
            if abs(result["if_hz"] - if_hz) > 100:
                raise RadioError("RX LO did not settle to requested IF: %s" % result["if_hz"])
            if result["sample_rate_hz"] != SAMPLE_RATE_HZ:
                raise RadioError("ISDB-T requires exactly 8126983 samples/s at the PHY")
            if result["adc_sample_rate_hz"] not in (None, SAMPLE_RATE_HZ):
                raise RadioError("ADC tap sample rate differs from 8126983 samples/s")
            if result["bandwidth_hz"] != self.bandwidth_hz:
                raise RadioError("Driver bandwidth readback differs from the request")
            if result["gain_mode"] != self.gain_mode:
                raise RadioError("Driver gain mode readback differs from the request")
            if self.rf_port is not None and result["rf_port"] != self.rf_port:
                raise RadioError("Driver RX port readback differs from the request")
            if self.gain_mode == "manual" and abs(result["gain_db"] - float(self.gain_db)) > 0.01:
                raise RadioError("Driver manual gain readback differs from the request")
            self._changed = True  # The capture temporarily changes scan state.
            result["iq"] = iq_summary(self.io.prime(), self._widths)
            self._restore_scan(scan)
            self._idle()
            result.update(requested_if_hz=if_hz, prime_samples=PRIME_SAMPLES,
                          iio_buffer_running=False, adc_gate="I0/Q0 primed; board verification pending")
            return result
        except BaseException as error:
            self._failed = True
            try:
                self._restore()
            except Exception as restore_error:
                raise RadioError("Tuning failed: %s; %s" % (error, restore_error)) from error
            raise

    def _restore(self):
        if not self._changed:
            return
        self._idle()
        errors = []
        # Sampling rate/bandwidth/LO can reload gain tables; restore gain last.
        for key in ("sample_rate_hz", "bandwidth_hz", "rf_port", "if_hz", "gain_mode", "gain_db"):
            if key == "gain_db" and self._saved["gain_mode"] != "manual":
                continue  # AGC's instantaneous gain is not a writable setting.
            try:
                self._set(key, self._saved[key])
                actual = self.io.read(self.paths[key])
                if key == "gain_db":
                    matches = abs(_number(actual) - float(self._saved[key])) <= 0.01
                elif key == "if_hz":
                    matches = abs(int(actual) - int(self._saved[key])) <= 100
                else:
                    matches = actual == self._saved[key]
                if not matches:
                    raise RadioError("readback differs from saved setting")
            except Exception as error:
                errors.append("restore %s: %s" % (key, error))
        try:
            self._restore_scan(self._scan_saved)
        except Exception as error:
            errors.append(str(error))
        if errors:
            raise RadioError("RX restore incomplete: " + "; ".join(errors))
        self._changed = False

    def close(self, *, keep_on_error=False):
        if self._entered:
            try:
                self._restore()
            except BaseException:
                self._failed = True
                raise
            finally:
                if not (keep_on_error and self._changed):
                    self._entered = False
                    self.io.unlock()

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.close()
        except Exception as error:
            if exc is not None:
                raise RadioError("Receiver error: %s; %s" % (exc, error)) from exc
            raise
        return False
