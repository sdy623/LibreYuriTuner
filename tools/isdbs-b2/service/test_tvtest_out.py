import socket
import struct
import unittest
from unittest.mock import MagicMock, patch

from yurituner.tvtest_out import TVTestOut


def packets(count):
    return b"".join(b"\x47\x61\x40" + bytes([0x90 | (n & 15)]) +
                    n.to_bytes(4, "big") + bytes(180) for n in range(count))


class TVTestOutTest(unittest.TestCase):
    def test_loopback_groups_bytes_unchanged_and_flushes_short_tail(self):
        data = packets(17)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as consumer:
            consumer.bind(("127.0.0.1", 0))
            consumer.settimeout(2)
            with TVTestOut(consumer.getsockname()[1]) as branch:
                branch.feed(data[:188])
                branch.feed(data[188:188*9])
                branch.feed(b"")
                branch.feed(data[188*9:])
                self.assertEqual(3, branch.stats()["pending_packets"])
            groups = [consumer.recvfrom(1500) for _ in range(3)]
        self.assertEqual([1324, 1324, 572], [len(wire) for wire, _ in groups])
        for idx, (wire, (addr, _)) in enumerate(groups):
            self.assertEqual("127.0.0.1", addr)
            self.assertEqual((b"LSD1", idx), struct.unpack("!4sI", wire[:8]))
        self.assertEqual(data, b"".join(wire[8:] for wire, _ in groups))
        self.assertEqual(dict(accepted_packets=17, sent_packets=17, sent_datagrams=3,
                              dropped_packets=0, dropped_datagrams=0, last_error=None,
                              pending_packets=0, closed=True), branch.stats())

    def test_nonblocking_send_failure_and_wrap_do_not_break_other_consumers(self):
        sock = MagicMock(spec=socket.socket)
        sock.sendto.side_effect = [BlockingIOError("buffer full"), 1324, 0]
        with patch("yurituner.tvtest_out.socket.socket", return_value=sock):
            with TVTestOut() as branch:
                branch._sequence = 0xFFFFFFFF
                branch.feed(packets(16))
                self.assertEqual(7, branch.stats()["dropped_packets"])
                self.assertEqual(2, branch.stats()["pending_packets"])
        sock.setblocking.assert_called_once_with(False)
        sock.close.assert_called_once_with()
        self.assertEqual([0xFFFFFFFF, 0, 1], [
            struct.unpack("!4sI", call.args[0][:8])[1] for call in sock.sendto.call_args_list
        ])
        self.assertEqual(dict(accepted_packets=16, sent_packets=7, sent_datagrams=1,
                              dropped_packets=9, dropped_datagrams=2,
                              last_error="short UDP send", pending_packets=0,
                              closed=True), branch.stats())
        branch.close()
        sock.close.assert_called_once_with()

    def test_rejects_corrupt_framing_without_changing_existing_tail(self):
        sock = MagicMock(spec=socket.socket)
        sock.sendto.side_effect = lambda wire, _: len(wire)
        with patch("yurituner.tvtest_out.socket.socket", return_value=sock), TVTestOut() as branch:
            branch.feed(packets(1))
            for invalid in (b"\x47", packets(7) + bytes(188)):
                with self.assertRaisesRegex(ValueError, "sync-aligned"):
                    branch.feed(invalid)
                self.assertEqual(1, branch.stats()["accepted_packets"])
                self.assertEqual(1, branch.stats()["pending_packets"])
        with self.assertRaisesRegex(RuntimeError, "closed"):
            branch.feed(packets(1))

    def test_port_is_fixed_loopback_and_must_be_explicitly_valid(self):
        for invalid in (0, 65536, False, "21510", ("0.0.0.0", 21510)):
            with self.assertRaises(ValueError):
                TVTestOut(invalid)


if __name__ == "__main__":
    unittest.main()
