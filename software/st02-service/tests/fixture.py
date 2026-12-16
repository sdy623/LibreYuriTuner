"""Two original synthetic services, dummy ES bytes, no broadcast media or metadata."""
from functools import lru_cache
from pathlib import Path
from struct import pack
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/isdbs-b2/service"))
from yurituner.transport import psi

# Test numbers only. Do not send these to a live receiver.
RF, TSID, SID_A, SID_B = 473_142_857, 32001, 2001, 2002
GROUPS, PER_GROUP = 288, 128
PROGRAMS = ((SID_A, 0x1000, 0x100), (SID_B, 0x1001, 0x110))

@lru_cache(maxsize=1)
def mux():
    pat = b"".join(pack(">HH", sid, 0xe000 | pmt) for sid, pmt, _ in PROGRAMS)
    tables = [(0, psi.section(0, TSID, 0, pat))]
    for sid, pmt, video in PROGRAMS:
        body = pack(">HHBHHBHH", 0xe000 | video, 0xf000,
                    0x02, 0xe000 | video, 0xf000, 0x0f, 0xe000 | (video + 1), 0xf000)
        tables.append((pmt, psi.section(2, sid, 0, body)))
    data = bytearray()
    for group in range(GROUPS):
        for pid, section in tables:
            data.extend(psi.packetize(pid, section, group & 15)[0])
        for i in range(PER_GROUP - len(tables)):
            # Exercise null and scrambling-bit preservation; no cryptography.
            pid = (0x100, 0x101, 0x110, 0x111, 0x1fff)[i % 5]
            flag = 0x80 if pid == 0x110 else 0
            header = bytes((0x47, pid >> 8, pid & 255, 0x10 | flag | ((group*25+i//5) & 15)))
            data.extend((header + pack(">II", group, i)).ljust(188, b"\xff"))
    return bytes(data)
