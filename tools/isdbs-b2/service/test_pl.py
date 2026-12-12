"""Local NumPy-only checks of the teaching model and B2b survey conventions."""
import unittest
import numpy as np
from yurituner import pl


class SurveyTest(unittest.TestCase):
    def test_both_signs_and_per_input_sample_step(self):
        self.assertEqual(pl.BIN_HZ, 152.587890625)
        for k in (481, -481, 0):
            s = pl.survey(pl.training_iq(k * pl.BIN_HZ, noise_rms=0))
            self.assertEqual(s.signed_bin, k)
            self.assertEqual(s.step_q32, k * 16384)
            self.assertEqual(s.estimate_hz, k * pl.BIN_HZ)
            self.assertGreater(s.peak_ratio, 24)
            self.assertIn("Carrier offset (kHz)", s._repr_html_())

    def test_off_bin_residual(self):
        for offset in (-60000, 73500):
            s = pl.survey(pl.training_iq(offset))
            self.assertLessEqual(abs(s.estimate_hz - offset), pl.BIN_HZ/2)

    def test_no_false_correction_at_gate_or_on_silence(self):
        self.assertEqual(pl.Survey(5, 24, np.zeros(pl.N)).step_q32, 0)
        s = pl.survey(np.zeros(32768))
        self.assertEqual(s.step_q32, 0)
        self.assertIn("Bypass", s._repr_html_())
        self.assertAlmostEqual(pl.survey(np.eye(1, 32768, k=400)[0]).peak_ratio, 1, places=12)

    def test_survey_limits(self):
        for hz in (-312500, 312500, float("nan")):
            with self.assertRaises(ValueError):
                pl.training_iq(hz)
        with self.assertRaises(ValueError):
            pl.survey(np.zeros(32767))


if __name__ == "__main__":
    unittest.main()
