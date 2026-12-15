"""Bounded DSM-CC data carousel receiver, scoped to one PMT and one TS session.

Input must already have passed section framing, continuity and MPEG CRC checks.
No filesystem extraction, script execution or return channel.
"""
from collections import Counter
from struct import unpack_from, error as StructError


class Carousel:
    MAX_BYTES = 8 << 20
    MAX_MODULES = 512
    MAX_BLOCKS = 8192

    def __init__(self):
        self.counts = Counter()
        self.manifests = {}
        self.blocks = {}
        self.complete = {}

    def _announce(self, pid, body):
        download, block = unpack_from(">IH", body)
        pos = 18 + unpack_from(">H", body, 16)[0]
        count, = unpack_from(">H", body, pos)
        pos += 2
        if not block or count > self.MAX_MODULES:
            raise ValueError
        modules = {}
        for _ in range(count):
            mid, size, version, extra = unpack_from(">HIBB", body, pos)
            pos += 8 + extra
            if mid in modules:
                raise ValueError
            modules[mid] = (size, version)
        if pos + 2 + unpack_from(">H", body, pos)[0] != len(body):
            raise ValueError
        manifest = (download, block, modules)
        if self.manifests.get(pid) == manifest:
            return
        # Invalidate even a formerly complete object on a new DII generation.
        self.manifests.pop(pid, None)
        self.blocks.pop(pid, None)
        self.complete.pop(pid, None)
        budgets = [(size, unit) for _, unit, entries in [*self.manifests.values(), manifest]
                   for size, _ in entries.values()]
        if (len(budgets) > self.MAX_MODULES or sum(n for n, _ in budgets) > self.MAX_BYTES
                or sum((n+u-1)//u for n,u in budgets) > self.MAX_BLOCKS):
            self.counts["over_budget"] += 1
            return
        self.manifests[pid] = manifest
        self.blocks[pid] = {}
        self.complete[pid] = {}

    def _block(self, pid, download, body):
        mid, version, _, index = unpack_from(">HBBH", body)
        manifest = self.manifests.get(pid)
        if not manifest or manifest[0] != download or mid not in manifest[2]:
            self.counts["unmatched"] += 1
            return
        size, wanted = manifest[2][mid]
        unit = manifest[1]
        if version != wanted:
            self.counts["stale"] += 1
            return
        offset = index * unit
        if offset >= size or len(body)-6 != min(unit, size-offset):
            raise ValueError
        if mid in self.complete[pid]:
            return
        chunks = self.blocks[pid].setdefault(mid, {})
        chunk = body[6:]
        if index in chunks and chunks[index] != chunk:
            del self.blocks[pid][mid]
            self.counts["conflict"] += 1
            return
        chunks[index] = chunk
        if len(chunks) == (size+unit-1)//unit:
            self.complete[pid][mid] = b"".join(chunks[i] for i in range(len(chunks)))
            del self.blocks[pid][mid]

    def section(self, pid, data):
        if data[0] not in (0x3b,0x3c) or not data[5]&1:
            return
        try:
            proto, kind, message, ident, _, extra, length = unpack_from(">BBHIBBH", data, 8)
            if (proto, kind) != (17, 3) or len(data) != 24+length or extra > length:
                raise ValueError
            body = data[20+extra:-4]
            if data[0] == 0x3b and message == 0x1002:
                self._announce(pid, body)
                self.counts["dii"] += 1
            elif data[0] == 0x3c and message == 0x1003:
                self._block(pid, ident, body)
                self.counts["ddb"] += 1
        except (StructError, ValueError):
            self.counts["malformed"] += 1

    def report(self):
        return dict(counts=dict(self.counts),
                    announced=sum(len(m[2]) for m in self.manifests.values()),
                    completed=sum(len(c) for c in self.complete.values()),
                    bytes=sum(len(b) for c in self.complete.values() for b in c.values()))
