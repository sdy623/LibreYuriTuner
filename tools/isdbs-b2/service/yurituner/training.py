"""Deterministic teaching multiplexes: program tables and timing, no A/V content."""
from operator import index
from struct import pack

from .transport import psi


IF_HZ = 1_049_480_000
_ONID = 0x7FFE  # Teaching identity; not a discovered real network.
_MUX = {
    0x4010: ((151, 'Demo News'), (152, 'Demo Culture')),
    0x4012: ((171, 'Demo Sports'),),
}
_PACKET = 188
_GROUP = 128


def _frequency(value):
    hz = index(value)
    if not 70_000_000 <= hz <= 6_000_000_000:
        raise ValueError('Expected an IF from 70 MHz to 6 GHz, in Hz')
    return hz


def _events(tsid):
    for sid, name in _MUX[tsid]:
        for slot, label in enumerate(("Lesson", "Review")):
            title = b'\x0e' + (name+" / "+label).encode("ascii")
            text = b"jpn"+bytes([len(title)])+title+b"\0"
            desc = bytes([0x4d,len(text)])+text
            body = pack(">HHBBHHBBB",tsid,_ONID,1,0x4e,sid*2+slot,61000,0x12,slot*0x30,0)
            body += bytes.fromhex("003000")+pack(">H",0x8000|len(desc))+desc
            yield psi.section(0x4e,sid,0,body,slot,1)


def _sections(tsid):
    programs = [(sid, name, 0x1000+n, 0x100+2*n) for n, (sid, name) in enumerate(_MUX[tsid])]
    pat = b''.join(pack('>HH', sid, 0xe000 | pmt) for sid, _, pmt, _ in programs)
    sdt = pack('>HB', _ONID, 255)
    pmts = []
    for sid, name, pmt, video in programs:
        text = b'\x0e' + name.encode('ascii')  # Invoke the ARIB alphanumeric set.
        descriptor = bytes((0x48, len(text)+3, 0x01, 0x00, len(text))) + text
        sdt += pack('>HBH', sid, 0xfc, 0x8000 | len(descriptor)) + descriptor
        pmt_body = pack('>HHBHHBHH', 0xe000 | video, 0xf000,
                        0x02, 0xe000 | video, 0xf000, 0x0f, 0xe000 | (video+1), 0xf000)
        pmts.append((pmt, psi.section(2, sid, 0, pmt_body)))
    tables = [(0, psi.section(0, tsid, 0, pat)), *pmts, (17, psi.section(0x42, tsid, 0, sdt))]
    tables.extend((18, section) for section in _events(tsid))
    return tables, [video for _, _, _, video in programs]


def _groups(tsid, count):
    """128 packets per 16 ms, with PAT/PMT/SDT and one PCR per service per group."""
    tables, video_pids = _sections(tsid)
    cc = {p: 0 for pid in video_pids for p in (pid, pid+1)}
    for n in range(count):
        data = bytearray()
        for pid, section in tables:
            data.extend(psi.packetize(pid, section, cc.get(pid,0))[0])
            cc[pid]=(cc.get(pid,0)+1)&15
        for i in range(_GROUP - len(data)//_PACKET):
            service, packet = i % len(video_pids), i // len(video_pids)
            has_pcr = packet == 0
            pid = video_pids[service] + int(packet % 5 == 4)
            header = bytes((0x47, pid >> 8, pid & 255, (0x30 if has_pcr else 0x10) | cc[pid]))
            cc[pid] = (cc[pid] + 1) & 15
            if has_pcr:
                base = (n * 1440) % (1 << 33)
                header += b'\x07\x10' + ((base << 15) | 0x7e00).to_bytes(6, 'big')
            # Use identifiable dummy payload, not PES or playable media.
            data.extend((header + pack('>II', n, packet)).ljust(_PACKET, b'\xff'))
        yield bytes(data)


def discover(if_hz):
    """Read synthetic program tables; return the shape of a one-IF service scan."""
    hz = _frequency(if_hz)
    channels, pf = [], []
    if hz == IF_HZ:
        for tsid in _MUX:
            tables = psi.Tables()
            first = next(_groups(tsid, 1))
            pf.extend(s.hex() for s in _events(tsid))
            for pos in range(0, len(first), _PACKET):
                tables.feed(first[pos:pos+_PACKET])
            for service in tables.services():
                if any(s['stream_type'] in (0x02, 0x0f) for s in service['streams']):
                    channels.append(dict(if_hz=hz, tsid=service['tsid'], sid=service['service_id'],
                                         onid=service['original_network_id'], name=service['name'],
                                         pmt_pid=service['pmt_pid']))
    return dict(ok=True, channels=channels,
                attempts=[dict(if_hz=hz, locked=hz == IF_HZ, services=len(channels),
                               read_packets=len(_MUX)*_GROUP if hz==IF_HZ else 0,
                               other_services=[], eit_pf=pf)])


def batches(channel, packets, batch_size=2048):
    """Return a selected synthetic TS_ID as aligned blocks, including a partial tail."""
    packets, batch_size = index(packets), index(batch_size)
    if packets < 1 or not 1 <= batch_size <= 65536:
        raise ValueError('Expected a positive packet count and batch size of 1 to 65536')
    tsid, sid = channel['tsid'], channel['sid']
    if channel['if_hz'] != IF_HZ or sid not in dict(_MUX.get(tsid, ())):
        raise ValueError('Select a service found in the teaching scan')
    groups = _groups(tsid, (packets + _GROUP - 1) // _GROUP)
    pending = bytearray()
    while packets:
        count = min(packets, batch_size)
        size = count * _PACKET
        while len(pending) < size:
            pending.extend(next(groups))
        yield bytes(pending[:size])
        del pending[:size]
        packets -= count
