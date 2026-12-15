"""Offline pipe fixture. Both virtual IFs deliberately reuse the same recordings."""
import os
from pathlib import Path
import struct
import sys
import time


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from worker import main

ROOT = Path(os.environ.get("LIBREYURI_B2_WORKSPACE", HERE.parent.parent.parent.parent))
RECORDINGS = (ROOT / "analysis/isdbs-b2/yuri-b2b-cfo-online-01" /
              "live-4d2bff11f4f7/windows-ts-2a4a9347")
IDS = (0x4010, 0x4011, 0x4012)


class Replay:
    ids = IDS
    packets = 17536
    def __init__(self, emit):
        self.emit = emit
        self.running = False
        self.epoch = 0
        self.files = {}

    def tune(self, hz, tsid):
        if not self.files:
            for i in self.ids:
                data = (RECORDINGS / f"ts-{i:04x}.ts").read_bytes()
                if len(data) != self.packets*188:
                    raise ValueError("expected original short unfiltered TS")
                self.files[i] = data
        self.frequency = hz
        self.locked = hz in (1_049_480_000, 1_087_840_000)
        self.tsid = tsid
        self.running = True
        self.epoch += 1
        self.index = self.count = 0
        self.start = time.monotonic()
        return hz

    def switch(self, hz, tsid, epoch):
        if (self.running and self.locked and epoch == self.epoch and
                hz == self.frequency and self.tsid and tsid):
            self.tsid = tsid
            return hz
        return None

    def fifo(self):
        return [self.count, self.count, 0, 0, int(self.count > 0), 0, self.count,
                self.index * len(self.ids) - self.count]

    def status(self):
        cycles = int((time.monotonic()-self.start)*80_000_000) & 0xffffffff
        fields = [self.epoch, 3 if self.locked else 1, 0, 0, 0, 0,
                  self.index * len(self.ids), *self.fifo(), 0, 0, 0, 0, cycles]
        self.emit(b"S", (" ".join(str(n & 0xffffffff) for n in fields)+" nan nan").encode())
        return self.locked

    def step(self):
        due = int((time.monotonic()-self.start)*11563)
        if not self.locked or due - self.index < 64:
            return False
        block = bytearray()
        for i in range(self.index, self.index+64):
            pos = 188*(i % self.packets)
            for lane, tsid in enumerate(self.ids):
                if self.tsid in (0, tsid):
                    block.extend(self.files[tsid][pos:pos+188])
                    block.extend(struct.pack("<II", tsid, (len(self.ids)*i+lane) & 0xffffffff))
                    self.count += 1
        self.index += 64
        if block:
            self.emit(b"D", block)
        return bool(block)

    def stop(self):
        if self.running:
            self.status()
            self.emit(b"F", " ".join(str(n & 0xffffffff) for n in self.fifo()).encode())
            self.running = False

    def close(self):
        self.running = False


if __name__ == "__main__":
    if sys.argv[1:]:
        sys.exit("mock worker accepts no arguments; never use as --hardware")
    sys.exit(main(Replay))
