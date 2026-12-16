"""Read TST2 ring pages only; the 16 MiB PL scratch is never read by PS."""
import struct
import time

CAPACITY, WORDS, RECORD, PACKET = 32768, 49, 196, 188
MASK = 0xffffffff
TAG_SEQ = struct.Struct("<II")


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


class MediaError(RuntimeError):
    """Bad media; discard only after a controlled AXI drain."""


class TsRing:
    """Advance the tail only after the committed TS batch is fully published.

    Parsing errors do not release the failed records to the decoder. Stopping
    the producer permits explicit discard of complete records; scratch reads
    and writes still have to become idle before freeing the shared allocation.
    """
    def __init__(self, rx):
        self.rx = rx

    def check_media(self):
        r = self.rx._read
        if r(0x428) or r(0x50) or r(0x54):
            raise MediaError("ISDB-T media error, FIFO drop or malformed record")

    def step(self, send=None, *, discard=False):
        rx = self.rx
        with rx._guard:
            epoch, tail = rx._epoch, rx._tail
            rx._check_consumer(epoch, tail)
            need(not rx._read(0x204) & 4, "ISDB-T AXI DMA fault")
            if not discard:
                self.check_media()
            available = (rx._read(0x48)-tail) & MASK
            need(available <= CAPACITY, "ISDB-T invalid ring occupancy")
            if not available:
                return False
            pos = tail % CAPACITY
            count = min(available, 512, CAPACITY-pos)
            if not discard:
                view = rx._buffer[pos*WORDS:(pos+count)*WORDS]
                view.invalidate()
                # Only remove the per-record tag and sequence fields. Do not
                # filter TS, null PID, adaptation, scrambling bits or TEI.
                raw = memoryview(view).cast("B").tobytes()
                for i in range(count):
                    offset = i*RECORD
                    tag, seq = TAG_SEQ.unpack_from(raw, offset+PACKET)
                    if raw[offset] != 0x47 or tag or seq != ((tail+i) & MASK):
                        raise MediaError("invalid TST2 sync, tag or sequence")
                data = b"".join(raw[o:o+PACKET] for o in range(0,len(raw),RECORD))
                rx._check_consumer(epoch, tail)
                self.check_media()
                send(data)  # Frames() only returns once the entire pipe frame is sent
            rx._check_consumer(epoch, tail)
            end = (tail+count) & MASK
            rx._mmio.write(0x4c, end)
            rx._check_consumer(epoch, end)
            rx._tail = end
            return True

    def drain(self, *, timeout=4.0):
        rx = self.rx
        with rx._guard:
            rx._check_consumer(rx._epoch, rx._tail)
            rx._mmio.write(0x10, 0)
            need(not rx._read(0x10), "ISDB-T RX did not stop")
        end = time.monotonic()+timeout
        while True:
            progress = self.step(discard=True)
            if not (rx._read(0x5c) or rx._read(0x204) & 2 or rx._read(0x48) != rx._tail):
                break
            if time.monotonic() >= end:
                raise TimeoutError("ISDB-T ring or scratch has not drained; keep buffer pinned")
            if not progress:
                time.sleep(.001)
        rx.stop(timeout=max(0, end-time.monotonic()))
        rx._check_consumer(rx._epoch, rx._tail)
        fifo = [rx._read(a) for a in (0x48,0x4c,0x50,0x54,0x58,0x5c,0x64,0x68)]
        need(fifo[0] == fifo[1] == fifo[6] and not fifo[5] and not rx._read(0x204),
             "ISDB-T DDR drain readback failed; keep buffer pinned")
        return fifo