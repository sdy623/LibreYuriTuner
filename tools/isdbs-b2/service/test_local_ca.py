import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from yurituner import local_ca
from yurituner.local_ca import LocalCA, LocalCAError


def packet(scrambled=False):
    return bytes((0x47, 0x41, 0x40, 0x90 if scrambled else 0x10)) + bytes(184)


class Decoder:
    """One-packet buffering, replaying plaintext chosen independently of input."""
    def __init__(self, *, scrambled=False, missing_sid=False, residual=0, lost_tail=False):
        self.pending = self.output = b""
        self.out_packet = packet(scrambled)
        self.missing_sid = missing_sid
        self.residual = residual
        self.lost_tail = lost_tail
        self.closed = False

    def put(self, data):
        await_decode = self.pending + self.out_packet * (len(data) // 188)
        self.output, self.pending = await_decode[:-188], await_decode[-188:]
        return 0

    def get(self):
        data, self.output = self.output, b""
        return data

    def program(self, sid):
        if not self.missing_sid:
            return SimpleNamespace(uncleared=self.residual, unpurchased=0)
        return None

    def flush(self):
        self.output, self.pending = (b"" if self.lost_tail else self.pending), b""
        return 0

    def close(self):
        self.closed = True


class LocalCATest(unittest.TestCase):
    def test_stream_startup_flush_and_telemetry(self):
        model = Decoder()
        with patch.object(local_ca, "_Native", return_value=model), LocalCA(sid=151) as ca:
            self.assertEqual(ca.feed(packet(True)), b"")
            self.assertEqual(ca.status()["state"], "waiting")
            self.assertEqual(ca.feed(packet(True) * 3), packet() * 3)
            self.assertEqual(ca.finish(), packet())
            s = ca.status()
            self.assertEqual((s["packets_in"], s["packets_out"], s["scrambled_in"],
                              s["scrambled_out"], s["selected_uncleared"]), (4, 4, 4, 0, 0))
            self.assertEqual(s["state"], "finished")
            self.assertFalse(s["emm"])
            with self.assertRaisesRegex(LocalCAError, "fresh"):
                ca.finish()
        self.assertTrue(model.closed)

    def test_selected_sid_is_independent_of_unrelated_flags(self):
        model = Decoder(scrambled=True)
        with patch.object(local_ca, "_Native", return_value=model), LocalCA(sid=151) as ca:
            self.assertEqual(ca.feed(packet(True) * 2), packet(True))
            self.assertEqual(ca.finish(), packet(True))
            self.assertEqual(ca.status()["scrambled_out"], 2)
            self.assertEqual(ca.status()["selected_uncleared"], 0)

    def test_residual_rejected_before_delivery(self):
        for sid, residual in [(None, 0), (151, 1)]:
            with self.subTest(sid=sid):
                model = Decoder(scrambled=True, residual=residual)
                with patch.object(local_ca, "_Native", return_value=model), LocalCA(sid=sid) as ca:
                    with self.assertRaisesRegex(LocalCAError, "scrambled|authorized"):
                        ca.feed(packet(True) * 2)
                    self.assertEqual(ca.status()["packets_out"], 0)
                    self.assertEqual(ca.status()["state"], "failed")
                    with self.assertRaisesRegex(LocalCAError, "fresh"):
                        ca.feed(packet(True))
                self.assertTrue(model.closed)

    def test_wrong_target_not_a_successful_preview(self):
        with patch.object(local_ca, "_Native", return_value=Decoder(missing_sid=True)), LocalCA(151) as ca:
            with self.assertRaisesRegex(LocalCAError, "SID 151"):
                ca.feed(packet() * 2)

    def test_truncated_or_misaligned_input(self):
        with patch.object(local_ca, "_Native", return_value=Decoder()), LocalCA() as ca:
            with self.assertRaisesRegex(ValueError, "188-byte"):
                ca.feed(b"short")
            with self.assertRaisesRegex(ValueError, "188-byte"):
                ca.feed(bytes(188))
            self.assertEqual(ca.status()["packets_in"], 0)

    def test_missing_tail_is_not_silent(self):
        with patch.object(local_ca, "_Native", return_value=Decoder(lost_tail=True)), LocalCA() as ca:
            self.assertEqual(ca.feed(packet()), b"")
            with self.assertRaisesRegex(LocalCAError, "1 input, 0 output"):
                ca.finish()

    def test_session_exclusivity_and_release_after_initializer_failure(self):
        with patch.object(local_ca, "_Native", side_effect=LocalCAError("cannot open card")):
            with self.assertRaisesRegex(LocalCAError, "cannot open card"):
                with LocalCA():
                    self.fail("Missing card acquired")
        with patch.object(local_ca, "_Native", side_effect=lambda _: Decoder()):
            with LocalCA():
                with self.assertRaisesRegex(LocalCAError, "already holds"):
                    with LocalCA():
                        self.fail("Two sessions acquired")
            with LocalCA() as ca:
                self.assertEqual(ca.finish(), b"")

    def test_explicit_or_environment_library(self):
        here = Path(__file__).resolve()
        self.assertEqual(local_ca._library_path(here), here)
        with patch.dict(os.environ, YURITUNER_CA_LIBRARY=str(here)):
            self.assertEqual(local_ca._library_path(None), here)
        with self.assertRaisesRegex(LocalCAError, "library not found"):
            local_ca._library_path(here / "not-existing.dll")


if __name__ == "__main__":
    unittest.main()
