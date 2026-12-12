"""Run with python -B test_dish.py. No PYNQ, IPython, network or radio required."""

import json
from pathlib import Path
import unittest

from yurituner import dish


def snapshot(tick, rssi=67.25):
    """Synthetic STATUS v1 subset. One tick = 200 ms, 2,312 selected packets."""
    return {
        "ok": True, "version": 1, "backend": "b2", "state": "playing",
        "session": 3, "actual_if_hz": 1_049_479_998, "tsid": 0x4010,
        "scanning": False, "locked": True, "signal_kind": "iio_rssi_db",
        "rf": {"rssi_db": rssi, "gain_db": 32, "mer_db": None, "cn_db": None},
        "fpga": {
            "valid": True, "age_ms": 50, "epoch": 42, "flags": 3, "ambiguous_gaps": 0,
            "run": {"cycles": tick * 16_000_000, "rs_bad": 0, "tmcc_errors": 0, "d": 0, "e": 0}
        },
        "transport": {"packets": tick * 2312, "cc": 0, "tei": 0, "rs_corrected_packets": 0},
    }


class Geometry(unittest.TestCase):
    def test_maspro_110e(self):
        # Published city reference, true north: MASPRO BC100RLCK manual, p.5.
        for lat, lon, az, el in ((43.06, 141.35, 221.7, 31.2),
                                 (35.68, 139.76, 224.4, 38.0),
                                 (26.21, 127.68, 215.8, 53.6)):
            with self.subTest(lat=lat):
                aim = dish.pointing(lat, lon, 110, height_m=40)
                self.assertTrue(aim.visible)
                self.assertAlmostEqual(aim.azimuth_deg, az, delta=0.2)
                self.assertAlmostEqual(aim.elevation_deg, el, delta=0.2)
                self.assertIsNone(aim.magnetic_deg)
                self.assertIn("<svg", aim._repr_html_())

    def test_zenith_and_hidden(self):
        zenith = dish.pointing(0, 180, -180, height_m=250)
        self.assertAlmostEqual(zenith.range_km, 42164 - 6378.137 - .25)
        self.assertAlmostEqual(zenith.elevation_deg, 90)
        self.assertIsNone(zenith.azimuth_deg)
        self.assertIsNone(dish.pointing(90, 10, 110).azimuth_deg)
        hidden = dish.pointing(0, 0, 180)
        self.assertFalse(hidden.visible)
        self.assertNotIn("rotate(", hidden._repr_html_())

    def test_declination_and_dateline(self):
        east = dish.pointing(0, 179, -179, declination_deg=-7)
        self.assertAlmostEqual(east.azimuth_deg, 90)
        self.assertAlmostEqual(east.magnetic_deg, 97)
        self.assertAlmostEqual(dish.pointing(0, -179, 179).azimuth_deg, 270)
        self.assertAlmostEqual(dish.pointing(-20, 110, 110, declination_deg=5).magnetic_deg, 355)

    def test_free_space_model(self):
        aim = dish.pointing(35.68, 139.76, 110, height_m=40)
        # ITU-R P.525-5: MHz / km form and 100 kW illustrative EIRP.
        from math import log10, sqrt
        approx_loss = 32.4 + 20 * log10(11727.48) + 20 * log10(aim.range_km)
        self.assertAlmostEqual(aim.free_space_loss_db(11_727_480_000), approx_loss, delta=.06)
        expected = 20 * log10(sqrt(30 * 100_000) / (aim.range_km * 1000) * 1e6)
        self.assertAlmostEqual(aim.free_space_field_dbuv_m(eirp_dbw=50), expected)
        self.assertRaises(ValueError, aim.free_space_loss_db, -1000)
        self.assertRaises(ValueError, dish.pointing(0, 0, 180).free_space_field_dbuv_m, eirp_dbw=50)

    def test_bad_inputs(self):
        for args in [(91, 0, 0), (1, 181, 0), (1, 20, -181), (1, float("nan"), 99)]:
            self.assertRaises(ValueError, dish.pointing, *args)
        self.assertRaises(ValueError, dish.pointing, 1, 2, 3, height_m=float("inf"))
        for rf, lo in [(0, 2), (3, 3), (0.5, 1), (True, 3)]:
            self.assertRaises(ValueError, dish.if_hz, rf, lo)
        self.assertRaises(ValueError, dish.dbuv, -50, ohms=60)
        self.assertRaises(ValueError, dish.field_dbuv_m, -50, ohms=75, antenna_factor_db_m=40,
                          gain_db=1, loss_db=-5)

    def test_frequency_and_calibrated_units(self):
        self.assertEqual(dish.if_hz(11_727_480_000, 10_678_000_000), 1_049_480_000)
        self.assertEqual(dish.if_hz(8_000, 10_000), 2_000)
        # Analog Devices, "CATV dBm, dBmV, and dBµV Conversions".
        self.assertAlmostEqual(dish.dbuv(-50, ohms=50), 56.9897, places=4)
        self.assertAlmostEqual(dish.dbuv(-50, ohms=75), 58.7506, places=4)
        self.assertAlmostEqual(dish.field_dbuv_m(-50, ohms=75, antenna_factor_db_m=40,
                                                loss_db=2, gain_db=8), 92.7506, places=4)


class Meter(unittest.TestCase):
    def setUp(self):
        self.meter = dish.PeakMeter(source="dish")
        self.assertEqual(self.meter.update(snapshot(1)).state, "wait")
        self.assertEqual(self.meter.update(snapshot(2, 65)).state, "peak")

    def test_direction_and_correction_rate(self):
        reading = self.meter.update(snapshot(3, -68))
        self.assertEqual(reading.vs_peak_db, -3)
        self.assertIn("−10", reading._repr_html_())
        frame = snapshot(4, 62)
        frame["transport"]["rs_corrected_packets"] = 1
        stronger = self.meter.update(frame)
        self.assertEqual(stronger.state, "peak")
        self.assertEqual(stronger.peak_db, -62)
        self.assertAlmostEqual(stronger.corrected_ppm, 1e6 / 2312)
        self.assertEqual(stronger.rs_bad, 0)

    def test_wall_never_suggests_aiming(self):
        wall = dish.PeakMeter()
        wall.update(snapshot(1))
        reading = wall.update(snapshot(2))
        self.assertEqual(reading.state, "wall")
        self.assertIsNone(reading.peak_db)
        self.assertNotIn("<svg", reading._repr_html_())
        self.assertRaises(ValueError, dish.PeakMeter, source="guess")

    def test_no_imaginary_signal(self):
        for n, rssi in enumerate((0, None, -128, float("nan")), 3):
            reading = self.meter.update(snapshot(n, rssi))
            self.assertEqual(reading.state, "no_rf")
            self.assertIsNone(reading.vs_peak_db)
        mock = self.meter.update(dict(snapshot(20), backend="mock"))
        self.assertEqual(mock.state, "mock")
        self.assertIsNone(mock.rssi_db)
        self.assertIsNone(mock.peak_db)
        self.assertIn("MOCK", mock._repr_html_())

    def test_not_a_clean_peak(self):
        for key in ("rs_bad", "tmcc_errors", "d", "e", "cc", "tei"):
            with self.subTest(key=key):
                meter = dish.PeakMeter(source="dish")
                meter.update(snapshot(10))
                meter.update(snapshot(11))
                bad = snapshot(12, 40)
                counters = bad["transport"] if key in ("cc", "tei") else bad["fpga"]["run"]
                counters[key] = 1
                reading = meter.update(bad)
                self.assertEqual(reading.state, "errors")
                self.assertEqual(reading.peak_db, -67.25)
        duplicate = self.meter.update(snapshot(2, 45))
        self.assertEqual(duplicate.state, "wait")
        self.assertIsNone(duplicate.packets)
        stall = snapshot(3, 45)
        stall["transport"]["packets"] = snapshot(2)["transport"]["packets"]
        self.assertEqual(self.meter.update(stall).state, "no_ts")

    def test_reset_and_gap(self):
        for key, value in (("session", 4), ("actual_if_hz", 1_087_840_000), ("tsid", 0x4011),
                           ("epoch", 43), ("ambiguous_gaps", 1), ("packets", 10)):
            with self.subTest(key=key):
                meter = dish.PeakMeter(source="dish")
                meter.update(snapshot(1))
                meter.update(snapshot(2))
                frame = snapshot(3, 32)
                section = frame if key in frame else frame["fpga"] if key in frame["fpga"] else frame["transport"]
                section[key] = value
                reading = meter.update(frame)
                self.assertEqual(reading.state, "wait")
                self.assertIsNone(reading.peak_db)
        stale = snapshot(4)
        stale["fpga"]["age_ms"] = 1001
        self.assertEqual(self.meter.update(stale).state, "stale")
        self.assertEqual(self.meter.update(snapshot(5)).state, "wait")
        self.assertEqual(self.meter.update(dict(snapshot(6), locked=False)).state, "unlock")
        self.assertEqual(self.meter.update(dict(snapshot(7), scanning=True)).state, "scan")
        self.assertRaises(ValueError, self.meter.update, {"ok": False})

    def test_lesson_locales(self):
        from unittest.mock import patch
        from yurituner import lab
        aim = dish.pointing(35.68, 139.76, 110)
        self.assertIn("True azimuth", aim.panel("en")._repr_html_())
        self.assertIn("天线指向", aim._repr_html_())
        with patch.object(lab, "Tuner") as tuner:
            tv = tuner.return_value.__enter__.return_value
            tv.status.return_value = snapshot(1)
            panel = next(lab.watch(source="dish", count=1, lang="en"))
            self.assertIn("Dish peak", panel._repr_html_())
            tv.tune.assert_not_called()
            tv.scan.assert_not_called()
            self.assertIsInstance(next(lab.watch(count=1)), dish.Reading)
        for obj in [aim, *(dish.Reading("dish", state) for state in dish._NOTES)]:
            self.assertNotRegex(obj.panel("en")._repr_html_(), r"[一-鿿]")
            with self.assertRaises(ValueError):
                obj.panel("bogus")

    def test_archived_idle_is_not_a_live_lock(self):
        path = Path(__file__).resolve().parents[3] / "analysis/isdbs-b2/receiver-v1/rc1/arm.json"
        if not path.is_file():
            self.skipTest("optional archived armhf mock run not available")
        archived = json.loads(path.read_text("utf-8"))["service"]["after_disconnect"]
        self.assertEqual(archived["fpga"]["flags"] & 3, 3)
        reading = self.meter.update(archived)
        self.assertEqual(reading.state, "idle")
        self.assertIsNone(reading.locked)
        self.assertIsNone(reading.peak_db)


if __name__ == "__main__":
    unittest.main()
