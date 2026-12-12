"""Optional loopback TS output for the original LSD1 BonDriver_LibreSDR.

Use the TVTest receive-only profile, not the TCP BonDriver_YuriTuner. When
the bridge owns the local card, send already-descrambled TS to a profile
that does not open the card. Packet payloads are passed through unchanged.
"""

import socket
from struct import Struct
from threading import Lock


DEFAULT_PORT = 21510
PACKET_SIZE = 188
GROUP_SIZE = 7 * PACKET_SIZE
HEADER = Struct("!4sI")


class TVTestOut:
    """One fixed-mux LSD1 sender. Close it to flush a final short datagram.

    `sent_packets` counts socket submissions, not receipt or playback.
    A blocked or failed send drops only this branch's datagram and advances
    the sequence; BonDriver can detect the missing datagram on its next read.
    """

    def __init__(self, port=DEFAULT_PORT):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("TVTest UDP port must be an integer in 1..65535")
        self.port = port
        self._target = ("127.0.0.1", port)
        self._lock = Lock()
        self._carry = b""
        self._sequence = 0
        self._counts = dict(accepted_packets=0, sent_packets=0, sent_datagrams=0,
                            dropped_packets=0, dropped_datagrams=0, last_error=None)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setblocking(False)
        except OSError:
            sock.close()
            raise
        self._sock = sock

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _send(self, payload):
        wire = HEADER.pack(b"LSD1", self._sequence) + payload
        self._sequence = (self._sequence + 1) & 0xFFFFFFFF
        packets = len(payload) // PACKET_SIZE
        try:
            if self._sock.sendto(wire, self._target) != len(wire):
                raise OSError("short UDP send")
        except OSError as exc:
            self._counts["dropped_packets"] += packets
            self._counts["dropped_datagrams"] += 1
            self._counts["last_error"] = str(exc)
        else:
            self._counts["sent_packets"] += packets
            self._counts["sent_datagrams"] += 1

    def feed(self, ts):
        """Accept a bytes batch of complete 188-byte TS packets."""
        with self._lock:
            if self._sock is None:
                raise RuntimeError("TVTest output is closed")
            size, extra = divmod(len(ts), PACKET_SIZE)
            if extra or ts[::PACKET_SIZE].count(0x47) != size:
                raise ValueError("TVTest output requires sync-aligned 188-byte TS packets")
            self._counts["accepted_packets"] += size
            data = self._carry + ts
            end = len(data) // GROUP_SIZE * GROUP_SIZE
            for pos in range(0, end, GROUP_SIZE):
                self._send(data[pos:pos+GROUP_SIZE])
            self._carry = data[end:]

    def close(self):
        with self._lock:
            if self._sock is None:
                return
            try:
                if self._carry:
                    self._send(self._carry)
            finally:
                self._carry = b""
                sock, self._sock = self._sock, None
                sock.close()

    def stats(self):
        """Snapshot of outbound attempts, including a not-yet-flushed tail."""
        with self._lock:
            return dict(self._counts, pending_packets=len(self._carry) // PACKET_SIZE,
                        closed=self._sock is None)
