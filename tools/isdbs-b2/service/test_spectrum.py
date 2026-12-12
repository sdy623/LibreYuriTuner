"""Offline IQ fixtures only. No radio, server, credentials or capture required."""
import json
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from yurituner import spectrum


class SpectrumTest(unittest.TestCase):
    def test_tone_frequency_sign_and_window_scaling(self):
        fs, n = 40_000_000, 1024
        tone = .5 * np.exp(2j * np.pi * np.arange(n * 3) / 8)
        for window in ("rect", "hann"):
            for samples, offset in ((tone, 5e6), (tone.conj(), -5e6)):
                result = spectrum.from_iq(samples, fs).analyze(n, window)
                self.assertEqual(result.peak_offset_hz, offset)
                # Normalized snapshots retain complex64 precision.
                self.assertAlmostEqual(result.rms_dbfs, 20 * math.log10(.5), delta=1e-6)
                self.assertEqual(result.bin_hz, 39062.5)
                self.assertAlmostEqual(result.enbw_hz, fs / n if window == "rect" else 1.5 * fs / (n - 1))
                self.assertAlmostEqual(result.psd.sum() * result.bin_hz, .25)
                self.assertAlmostEqual(result.psd.max() * result.enbw_hz, .25)

    def test_time_order_and_linear_mean(self):
        z = np.exp(2j * np.pi * np.arange(64) / 8)
        view = spectrum.from_iq(np.concatenate((z, .1 * z.conj())), 64).analyze(64, "rect")
        self.assertEqual(view.waterfall.shape, (2, 64))
        np.testing.assert_array_equal(view.freq_hz[view.waterfall.argmax(axis=1)], [8, -8])
        self.assertAlmostEqual(view.psd.sum(), (1 + .01) / 2)

    def test_zero_has_no_peak_and_demo_has_no_device_dependency(self):
        silence = spectrum.from_iq(np.zeros(1024, dtype=complex), 40e6).analyze()
        self.assertIsNone(silence.peak_offset_hz)
        self.assertEqual(silence.rms_dbfs, -math.inf)
        self.assertIn("—", silence.panel()._repr_html_())
        view = spectrum.demo().analyze()
        self.assertEqual(view.peak_offset_hz, 5e6)
        self.assertEqual(view.waterfall.shape, (32, 1024))
        for lang, label in (("zh", "合成教学信号"), ("en", "Synthetic lesson")):
            html = view.panel(lang)._repr_html_()
            self.assertIn(label, html)
            self.assertIn("data:image/png;base64,iVBOR", html)
            self.assertNotIn("http", html)
            self.assertNotIn("<script", html)
        with self.assertRaises(ValueError):
            view.panel("xx")

    def test_input_is_snapshotted_and_not_overread(self):
        work = np.ones(64, dtype="complex64")
        def source():
            yield work
            work.fill(2j)
            yield work
            self.fail("producer pulled after limit")

        a, b = spectrum.frames(source(), 40e6, full_scale=2, limit=2)
        np.testing.assert_array_equal(a.samples, .5)
        np.testing.assert_array_equal(b.samples, 1j)
        self.assertFalse(a.samples.flags.writeable)
        with self.assertRaises(ValueError):
            next(spectrum.frames(source(), 40e6, limit=0))

    def test_invalid_inputs_and_fft(self):
        z = np.ones(1000, dtype=complex)
        for data, fs, scale in ((z, 0, 1), (z, 1, 0), (z, np.nan, 1), ([1], 1, 1),
                                ([complex(np.nan)], 1, 1), (z[:, None], 1, 1),
                                (np.ones(262145, dtype=complex), 1, 1)):
            with self.assertRaises(ValueError):
                spectrum.from_iq(data, fs, full_scale=scale)
        block = spectrum.from_iq(z, 1)
        for n in (0, 32, 1000, 128, 16384):
            with self.assertRaises(ValueError):
                block.analyze(n)
        with self.assertRaises(ValueError):
            spectrum.demo().analyze(window="triangle")


class SigMFTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.sigmf-data"
        self.meta = self.path.with_suffix(".sigmf-meta")
        lanes = np.array([[1, 2], [512, -1024], [-2048, 256], [100, 200]], dtype="<i2")
        self.path.write_bytes(lanes.tobytes())
        self.spec = {"global": {"core:datatype": "ci16_le", "core:sample_rate": 40e6,
                                "isdb:full_scale": 2048, "isdb:sample_pairs": 4},
                     "captures": [{"core:frequency": 1049479998, "core:sample_start": 0}]}
        self.write_meta()

    def write_meta(self):
        self.meta.write_text(json.dumps(self.spec), encoding="utf-8")

    def test_sign_endianness_offset_and_scale(self):
        pair = spectrum.load(self.meta, start=1, count=2)
        np.testing.assert_array_equal(pair.samples, [.25 - .5j, -1 + .125j])
        self.assertEqual(pair.center_hz, 1049479998)
        self.assertEqual(pair.sample_rate_hz, 40e6)
        self.assertEqual(pair.full_scale, 2048)
        a, b = spectrum.blocks(self.path, count=2, limit=2)
        self.assertEqual((a.start, b.start), (0, 2))
        self.assertEqual(a.samples[-1], pair.samples[0])
        self.assertEqual(b.samples[0], pair.samples[-1])
        del self.spec["global"]["isdb:full_scale"]
        self.write_meta()
        self.assertEqual(spectrum.load(self.path, start=2, count=1).samples[0], (-1 + .125j) / 16)

    def test_refuse_partial_reads_and_unsupported_layouts(self):
        for start, count in ((-1, 2), (2, 3), (0, 0)):
            with self.assertRaises(ValueError):
                spectrum.load(self.path, start=start, count=count)
        for key, value in (("isdb:sample_pairs", 5), ("core:num_channels", 2),
                           ("core:datatype", "ci16_be"), ("isdb:full_scale", 0)):
            old = self.spec["global"].get(key, 1)
            self.spec["global"][key] = value
            self.write_meta()
            with self.assertRaises(ValueError):
                spectrum.load(self.path, count=2)
            self.spec["global"][key] = old
        self.spec["captures"].append({"core:sample_start": 1})
        self.write_meta()
        with self.assertRaises(ValueError):
            spectrum.load(self.path, count=2)
        self.spec["captures"].pop()
        self.write_meta()
        self.path.write_bytes(b"\0" * 17)
        with self.assertRaises(ValueError):
            spectrum.load(self.path, count=2)


if __name__ == "__main__":
    unittest.main()
