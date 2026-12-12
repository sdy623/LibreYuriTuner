"""Safety and ownership regressions. Never bind the board backend."""
import unittest
from unittest.mock import patch

from yurituner import Tuner, lab

CHANNEL = dict(if_hz=1049480000, tsid=0x4010, sid=151)


class LabTests(unittest.TestCase):
    def test_no_connection_on_invalid_request(self):
        with patch("yurituner.lab.Tuner") as factory:
            for params in ({"backend": "b2"}, {"backend": "b2", "confirm_rf": "false"},
                           {"packets": 0}, {"packets": 131073}, {"backend": "guess"}):
                with self.assertRaises(ValueError):
                    lab.receive(**CHANNEL, **params)
            factory.assert_not_called()

    def test_no_retune_on_busy_or_unexpected_hardware(self):
        with patch("yurituner.lab.Tuner") as factory:
            client = factory.return_value.__enter__.return_value
            for state in (dict(backend="b2", state="idle"), dict(backend="mock", state="playing")):
                client.status.return_value = state
                with self.assertRaises(RuntimeError):
                    lab.receive(**CHANNEL)
            client.tune.assert_not_called()
            client.stop.assert_not_called()

    def test_interrupted_reader_closes_both_sockets(self):
        with patch("yurituner.client.socket.create_connection") as connect, patch.object(
                Tuner, "request", side_effect=RuntimeError("drain not acknowledged")):
            with self.assertRaises(KeyboardInterrupt):
                with Tuner() as tv:
                    tv.session = 1
                    tv.stream = stream = connect.return_value.makefile.return_value
                    raise KeyboardInterrupt
            self.assertIsNone(tv.stream)
            self.assertTrue(stream.close.called)
            connect.return_value.close.assert_called_once()

    def test_batches_cannot_cross_sessions(self):
        with patch("yurituner.client.socket.create_connection"), patch.object(
                Tuner, "request"), patch.object(Tuner, "read_packets", return_value=b"x"*188):
            with Tuner() as tv:
                tv.session = 1
                chunks = tv.batches(2, batch_size=1)
                self.assertEqual(len(next(chunks)), 188)
                tv.session = 2
                with self.assertRaisesRegex(RuntimeError, "Channel changed"):
                    next(chunks)

    def test_unconfirmed_drain_is_not_success(self):
        with patch("yurituner.lab.Tuner") as factory:
            tv = factory.return_value.__enter__.return_value
            tv.status.side_effect = [dict(backend="mock", state="idle"), {},
                                     dict(drained=False, state="stopping")]
            tv.batches.return_value = lab.training_stream(1)
            with self.assertRaisesRegex(RuntimeError, "not drained"):
                lab.receive(**CHANNEL, packets=128)
            tv.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
