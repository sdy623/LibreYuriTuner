"""In-memory ARIB EIT present/following. Each scan and tune starts a fresh epoch."""
from collections import Counter
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

if Path(__file__).with_name("_si.py").is_file():
    from . import _si as si
else:
    spec = spec_from_file_location("_guide_si", Path(__file__).resolve().parents[4]/"LibreYuriTuner/station-guide/si.py")
    si = module_from_spec(spec)
    spec.loader.exec_module(si)


def key(row):
    return row.get("onid"), row["tsid"], row["sid"]


class PresentFollowing:
    def __init__(self, channels):
        self.keys = {key(c) for c in channels if c.get("onid")}
        self.stats = Counter()
        self.reader = si.PacketReader([18], self.stats)
        self.events = {}
        self.versions = {}

    def section(self, data, index=0):
        if not data or data[0] not in (0x4e,0x4f):
            return
        if (not 18 <= len(data) <= 4096 or not data[1]&128 or not data[5]&1 or
                len(data)!=3+(int.from_bytes(data[1:3],"big")&4095) or data[6]>data[7]
                or si._psi.crc32(data)):
            self.stats["invalid_pf"] += 1
            return
        k = tuple(int.from_bytes(data[i:i+2],"big") for i in (10,8,3))
        if k not in self.keys:
            return
        try:
            meta, events = si._eit(data,si._header(data,index))
        except (ValueError,IndexError,OverflowError):
            self.stats["invalid_pf"] += 1
            return
        # Actual (0x4e) and other-TS (0x4f) have independent version domains.
        k = (k,data[0])
        if self.versions.get(k) != meta["version"]:
            self.events[k] = {}
            self.versions[k] = meta["version"]
        self.events[k][meta["section_number"]] = events[0] if events else None

    def feed(self, block):
        for _,index,section in self.reader.block(block):
            if section[0]==0x4e:
                self.section(section,index)

    def pair(self, row):
        actual = self.events.get((key(row),0x4e),{})
        other = self.events.get((key(row),0x4f),{})
        # An explicitly empty slot is meaningful: do not replace it.
        return tuple(actual.get(n,other.get(n)) for n in (0,1))


def label(event):
    if not event:
        return "—"
    stamp = (event.get("start_jst") or "")[11:16]
    name = event.get("title") or f'Event {event["event_id"]}'
    return f"{stamp}  {name}".strip()
