"""Read one already-captured 188-byte ISDB-S transport, without tuning."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path


_PSI_PATH = Path(__file__).resolve().with_name("_psi.py")
if not _PSI_PATH.is_file():
    _PSI_PATH = Path(__file__).resolve().parents[2] / "tools/isdbs-b2/tuner/psi.py"
_SPEC = importlib.util.spec_from_file_location("_receiver_psi", _PSI_PATH)
_psi = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_psi)
_JST_EPOCH = datetime(1858, 11, 17, tzinfo=timezone(timedelta(hours=9)))
_FIXED_PIDS = (0x00, 0x10, 0x11, 0x12, 0x14)
_POLARIZATIONS = ("linear-horizontal", "linear-vertical", "circular-left", "circular-right")


def _need(ok, why):
    if not ok:
        raise ValueError(why)


def _u16(data, offset):
    _need(offset + 2 <= len(data), "short 16-bit field")
    return data[offset] << 8 | data[offset + 1]


def _bcd(data):
    number = 0
    for b in data:
        hi, lo = b >> 4, b & 15
        _need(hi <= 9 and lo <= 9, "invalid BCD")
        number = number * 100 + 10 * hi + lo
    return number


def _seconds(data, civil=False):
    if data == b"\xff" * 3:
        return None
    hr, minute, sec = (_bcd(bytes((b,))) for b in data)
    _need(minute < 60 and sec < 60 and (not civil or hr < 24), "invalid BCD time")
    return hr * 3600 + minute * 60 + sec


def _time(data):
    if data == b"\xff" * 5:
        return None
    second = _seconds(data[2:5], civil=True)
    mjd = _u16(data, 0)
    _need(second is not None and mjd >= 15079, "invalid MJD/BCD time")
    return (_JST_EPOCH + timedelta(days=mjd, seconds=second)).isoformat()


def _sized(data, offset):
    _need(offset < len(data), "short string length")
    end = offset + 1 + data[offset]
    _need(end <= len(data), "short string")
    return data[offset + 1:end], end


# ARIB STD-B24 Part 2, table 7-10: assigned Unicode equivalents for
# frequently encountered marks. Keep unmapped glyphs visibly incomplete.
_MARKS = {
    0x7A50: 0x1F14A, 0x7A51: 0x1F14C, 0x7A52: 0x1F13F,
    0x7A53: 0x1F146, 0x7A54: 0x1F14B, 0x7A55: 0x1F210,
    0x7A56: 0x1F211, 0x7A57: 0x1F212, 0x7A58: 0x1F213,
    0x7A59: 0x1F142, 0x7A5A: 0x1F214, 0x7A5B: 0x1F215,
    0x7A5C: 0x1F216, 0x7A5D: 0x1F14D, 0x7A5E: 0x1F131,
    0x7A5F: 0x1F13D, 0x7A60: 0x2B1B, 0x7A61: 0x2B24,
    0x7A62: 0x1F217, 0x7A63: 0x1F218, 0x7A64: 0x1F219,
    0x7A65: 0x1F21A, 0x7A66: 0x1F21B, 0x7A67: 0x26BF,
    0x7A68: 0x1F21C, 0x7A69: 0x1F21D, 0x7A6A: 0x1F21E,
    0x7A6B: 0x1F21F, 0x7A6C: 0x1F220, 0x7A6D: 0x1F221,
    0x7A6E: 0x1F222, 0x7A6F: 0x1F223, 0x7A70: 0x1F224,
    0x7A71: 0x1F225, 0x7A72: 0x1F14E, 0x7A73: 0x3299,
    0x7A74: 0x1F200,
}
_ONE_BYTE = {0x30: "hira", 0x31: "kata", 0x36: "alpha", 0x37: "hira",
             0x38: "kata", 0x49: "half", 0x4A: "alpha"}
_TWO_BYTE = {0x42: "kanji", 0x39: "plane1", 0x3A: "plane2", 0x3B: "gaiji"}


def _graphic(kind, first, second=None):
    if kind in ("hira", "kata", "half", "alpha"):
        pre = {"hira": b"\x19", "kata": b"\x1d", "half": b"\x1b\x28I", "alpha": b"\x0e"}[kind]
        return _psi.decode_text(pre + bytes((first,)))[0]
    if kind in _TWO_BYTE.values():
        if kind in ("kanji", "gaiji") and (first << 8 | second) in _MARKS:
            return chr(_MARKS[first << 8 | second])
        pair = bytes((first | 0x80, second | 0x80))
        if kind == "kanji":
            return pair.decode("euc_jp")
        if kind == "plane1":
            return pair.decode("euc_jis_2004")
        if kind == "plane2":
            # The EUC codec can additionally accept JIS X 0212 rows;
            # only these rows belong to X 0213 plane 2.
            row = first - 0x20
            if row in (1, 3, 4, 5, 8, 12, 13, 14, 15) or 78 <= row <= 94:
                return (b"\x8f" + pair).decode("euc_jis_2004")
    return "\ufffd"


def decode_text(data):
    """Decode ARIB SI; unrenderable glyphs stay U+FFFD, not guessed text."""
    if 0x1b not in data and 0x19 not in data and 0x1d not in data:
        result, good = _psi.decode_text(data)
        if good:
            return result, True
    sets = [("kanji", 2), ("alpha", 1), ("hira", 1), ("kata", 1)]
    gl, gr, shift = 0, 2, None
    pos, out, complete = 0, [], True
    while pos < len(data):
        b = data[pos]
        pos += 1
        if b == 0x1B:
            if pos == len(data):
                complete = False
                break
            tag = data[pos]
            pos += 1
            if tag in (0x6E, 0x6F):
                gl = tag - 0x6C
                continue
            if tag in (0x7C, 0x7D, 0x7E):
                gr = 0x7F - tag
                continue
            width, slot = 1, 0
            if tag == 0x24:
                width = 2
                if pos == len(data):
                    complete = False
                    break
                tag = data[pos]
                pos += 1
            if 0x28 <= tag <= 0x2B:
                slot = tag - 0x28
                if pos == len(data):
                    complete = False
                    break
                tag = data[pos]
                pos += 1
            drcs = tag == 0x20
            if drcs:
                if pos == len(data):
                    complete = False
                    break
                tag = data[pos]
                pos += 1
            table = _TWO_BYTE if width == 2 else _ONE_BYTE
            sets[slot] = (table.get(tag) if not drcs else None, width)
            continue
        if b in (0x0e, 0x0f):
            gl = int(b == 0x0e)
        elif b in (0x19, 0x1d):
            shift = 2 if b == 0x19 else 3
        elif b in (0x20, 0xa0):
            out.append(" ")
        elif b == 0x0d:
            out.append("\n")
        elif b in (0x88, 0x89, 0x8a):
            continue  # size changes don't change the text
        elif 0x21 <= b <= 0x7e or 0xa1 <= b <= 0xfe:
            # SS2/SS3 consume the next GL graphic, not an intervening GR byte.
            if b >= 0x80:
                kind, width = sets[gr]
            else:
                kind, width = sets[gl if shift is None else shift]
                shift = None
            second = None
            if width == 2:
                # Do not swallow a following escape/control on a broken pair.
                if pos < len(data) and 0x21 <= (data[pos] & 0x7f) <= 0x7e and (data[pos] ^ b) < 0x80:
                    second = data[pos] & 0x7f
                    pos += 1
                else:
                    out.append("\ufffd")
                    continue
            try:
                out.append(_graphic(kind, b & 0x7f, second))
            except UnicodeError:
                out.append("\ufffd")
        else:
            # CSI and size control include non-text operands. Keep incomplete
            # rather than treating their operands as characters.
            complete = False
            if b == 0x9b:
                while pos < len(data) and 0x20 <= data[pos] <= 0x3f:
                    pos += 1
                if pos < len(data) and 0x40 <= data[pos] <= 0x7e:
                    pos += 1
            elif b == 0x8b and pos < len(data):
                pos += 1
    result = "".join(out)
    return result, complete and shift is None and "\ufffd" not in result


class _SectionAssembler(_psi._Assembler):
    """Reuse CC/duplicate/TEI/pointer handling, with per-table section limits."""

    def _append(self, data, new):
        if not self.buf and not new:
            return []
        self.buf.extend(data)
        result = []
        while self.buf:
            if self.buf[0] == 0xff:
                self.buf.clear()
                break
            if len(self.buf) < 3:
                break
            tid, flags, lo = self.buf[:3]
            length = ((flags & 15) << 8) | lo
            syntax = bool(flags & 128)
            if tid == 0x73:  # CRC even though the syntax is short
                valid, has_crc = not syntax and 11 <= length <= 1021, True
            elif tid == 0x70:
                valid, has_crc = not syntax and length == 5, False
            else:
                # EIT is limited to 4,096 total bytes, not the MPEG PSI limit.
                maximum = 4093 if 0x4e <= tid <= 0x6f else 1021
                required = 15 if 0x4e <= tid <= 0x6f else 9
                valid, has_crc = syntax and required <= length <= maximum, syntax
            if not valid:
                self.count["section_length"] += 1
                self.buf.clear()
                break
            end = 3 + length
            if len(self.buf) < end:
                break
            section = bytes(self.buf[:end])
            del self.buf[:end]
            if has_crc and _psi.crc32(section):
                self.count["crc"] += 1
            else:
                result.append(section)
            if not new:
                self.buf.clear()
                break
        return result


class PacketReader:
    """Keep section and continuity state across aligned TS blocks."""

    def __init__(self, pids, stats):
        self.stats = stats
        self.assemblers = {pid: _SectionAssembler(stats) for pid in pids}

    def block(self, block):
        _need(len(block) % 188 == 0, "not an aligned 188-byte transport")
        for offset in range(0, len(block), 188):
            n = self.stats["packets"]
            _need(block[offset] == 0x47, f"not an aligned 188-byte transport at packet {n}")
            self.stats["packets"] += 1
            pid = (block[offset+1] & 31) << 8 | block[offset+2]
            assembler = self.assemblers.get(pid)
            if assembler is None:
                continue
            packet = bytes(block[offset:offset+188])
            try:
                fields = _psi._packet(packet)
            except ValueError:
                self.stats["packet_syntax"] += 1
                assembler.buf.clear()
                assembler.cc = assembler.previous = None
            else:
                for section in assembler.feed(packet, fields):
                    yield pid, n, section

    def finish(self):
        self.stats["incomplete_at_end"] += sum(bool(a.buf) for a in self.assemblers.values())


def _packet_sections(path, pids, stats):
    reader = PacketReader(pids, stats)
    with Path(path).open("rb") as source:
        while (block := source.read(188 * 1024)):
            yield from reader.block(block)
    reader.finish()


def _header(section, packet):
    return dict(table_id=section[0], version=(section[5] >> 1) & 31,
                section_number=section[6], last_section_number=section[7], packet_index=packet)


def _network(sec, meta):
    data = sec[:-4]
    network_id = _u16(data, 3)
    pos = 10 + (_u16(data, 8) & 4095)
    descs = _psi._descriptors(data[10:pos])
    size = _u16(data, pos) & 4095
    pos += 2
    _need(pos + size == len(data), "NIT transport loop")
    names = [decode_text(b) for tag, b in descs if tag == 0x40]
    _need(len(names) <= 1, "duplicate NIT network name")
    name, good = names[0] if names else (None, False)
    meta = dict(meta, actual=sec[0] == 0x40, network_id=network_id)
    transports = []
    pairs = set()
    while pos < len(data):
        tsid, onid = _u16(data, pos), _u16(data, pos + 2)
        end = pos + 6 + (_u16(data, pos + 4) & 4095)
        _need(end <= len(data) and (onid, tsid) not in pairs, "NIT transport descriptors")
        pairs.add((onid, tsid))
        rf, orbital, polarization, modulation = None, None, None, None
        services = {}
        for tag, b in _psi._descriptors(data[pos + 6:end]):
            if tag == 0x43:
                _need(len(b) == 11 and rf is None, "NIT satellite delivery descriptor")
                rf = _bcd(b[:4]) * 10_000
                orbital = _bcd(b[4:6]) * (1 if b[6] & 0x80 else -1)
                polarization = _POLARIZATIONS[(b[6] >> 5) & 3]
                modulation = b[6] & 31
            elif tag == 0x41:
                _need(len(b) % 3 == 0, "NIT service list")
                for i in range(0, len(b), 3):
                    sid = _u16(b, i)
                    _need(sid not in services or services[sid] == b[i + 2], "conflicting NIT service type")
                    services[sid] = b[i + 2]
        transports.append(dict(meta, onid=onid, tsid=tsid, rf_hz=rf, orbital_tenths_east=orbital,
                               polarization=polarization, modulation=modulation, service_types=services))
        pos = end
    return dict(meta, name=name, name_complete=bool(name) and good), transports


def _station(sec, meta):
    data = sec[:-4]
    onid, tsid = _u16(data, 8), _u16(data, 3)
    _need(len(data) >= 11, "SDT header")
    meta = dict(meta, onid=onid, tsid=tsid, actual=sec[0] == 0x42)
    result, seen, pos = [], set(), 11
    while pos < len(data):
        sid = _u16(data, pos)
        end = pos + 5 + (_u16(data, pos + 3) & 4095)
        _need(sid not in seen and end <= len(data), "SDT service loop")
        seen.add(sid)
        name, good, service_type = None, False, None
        for tag, b in _psi._descriptors(data[pos + 5:end]):
            if tag == 0x48:
                _need(service_type is None, "duplicate SDT service descriptor")
                _, i = _sized(b, 1)  # provider name
                value, i = _sized(b, i)
                _need(i == len(b), "SDT name descriptor size")
                decoded, ok = decode_text(value)
                name = decoded if decoded.strip() not in ("", "-") else None
                good, service_type = bool(name) and ok, b[0]
        result.append(dict(meta, sid=sid, name=name, name_complete=good, service_type=service_type))
        pos = end
    return meta, result


def _short_event(data):
    _need(len(data) >= 5, "short_event_descriptor")
    title, pos = _sized(data, 3)
    text, pos = _sized(data, pos)
    _need(pos == len(data), "short_event_descriptor size")
    return data[:3], title, text


def _extended_event(data):
    _need(len(data) >= 6, "extended_event_descriptor")
    end = 5 + data[4]
    text, tail = _sized(data, end)
    _need(tail == len(data), "extended event text size")
    items, pos = [], 5
    while pos < end:
        label, pos = _sized(data, pos)
        value, pos = _sized(data, pos)
        _need(pos <= end, "extended event item size")
        items.append((label, value))
    return data[1:4], data[0] >> 4, data[0] & 15, items, text


def _event_text(descriptors):
    short, extended = {}, defaultdict(dict)
    for tag, data in descriptors:
        if tag == 0x4D:
            lang, a, b = _short_event(data)
            _need(lang not in short, "duplicate short event language")
            short[lang] = a, b
        elif tag == 0x4E:
            lang, num, last, items, text = _extended_event(data)
            _need(num <= last and num not in extended[lang], "extended event descriptor number")
            extended[lang][num] = last, items, text
    if not short and not extended:
        return None, None, False
    lang = b"jpn" if b"jpn" in short or b"jpn" in extended else min(short or extended)
    title, plain = short.get(lang, (b"", b""))
    title, title_ok = decode_text(title)
    plain, plain_ok = decode_text(plain)
    pieces = [plain] if plain else []
    parts, extended_ok = extended.get(lang, {}), True
    if parts:
        end = max(v[0] for v in parts.values())
        extended_ok = set(parts) == set(range(end + 1)) and all(v[0] == end for v in parts.values())
        if extended_ok:
            # An empty item label continues the preceding item, potentially
            # across descriptor boundaries and inside an ARIB escape or pair.
            combined, trailer = [], bytearray()
            for _, items, text in (parts[i] for i in range(end + 1)):
                for label, value in items:
                    if not label and combined:
                        combined[-1][1].extend(value)
                    else:
                        combined.append((label, bytearray(value)))
                trailer.extend(text)
            for label, value in combined:
                label, a = decode_text(label)
                value, b = decode_text(value)
                pieces.append((label + ": " if label else "") + value)
                extended_ok = extended_ok and a and b
            text, ok = decode_text(trailer)
            if text:
                pieces.append(text)
            extended_ok = extended_ok and ok
    return title or None, "\n".join(pieces) or None, bool(title) and title_ok and plain_ok and extended_ok


def _eit(sec, meta):
    data = sec[:-4]
    tid, num, last = sec[0], sec[6], sec[7]
    pf = tid in (0x4e, 0x4f)
    segment_last, last_table = data[12], data[13]
    _need(num <= segment_last <= last, "EIT segment bounds")
    if pf:
        _need(last <= 1 and last_table == tid, "EIT p/f section/table")
    else:
        _need((num >> 3) == (segment_last >> 3) and tid <= last_table <= (tid | 15), "EIT schedule segment/table")
    meta = dict(meta, onid=_u16(data, 10), tsid=_u16(data, 8), sid=_u16(data, 3),
                kind="pf" if pf else "schedule", actual=tid == 0x4e or 0x50 <= tid <= 0x5f,
                segment_last_section_number=segment_last, last_table_id=last_table)
    pos, events = 14, []
    while pos < len(data):
        _need(pos + 12 <= len(data), "EIT event header")
        end = pos + 12 + (_u16(data, pos + 10) & 4095)
        _need(end <= len(data), "EIT event descriptor loop")
        descriptors = _psi._descriptors(data[pos + 12:end])
        title, desc, complete = _event_text(descriptors)
        events.append(dict(meta, event_id=_u16(data, pos), start_jst=_time(data[pos + 2:pos + 7]),
                           duration_s=_seconds(data[pos + 7:pos + 10]), title=title,
                           description=desc, text_complete=complete, event_index=len(events),
                           running_status=data[pos + 10] >> 5))
        pos = end
    _need(not pf or len(events) <= 1, "multiple events in one EIT p/f slot")
    return dict(meta, event_count=len(events)), events


def _clock(sec, pos):
    if sec[0] == 0x73:
        data = sec[:-4]
        _need(10 + (_u16(data, 8) & 4095) == len(data), "TOT descriptor loop")
        _psi._descriptors(data[10:])
    jst = _time(sec[3:8])
    _need(jst is not None, "undefined broadcast clock")
    return dict(jst=jst, packet_index=pos, table_id=sec[0], crc_verified=sec[0] == 0x73)


def _programs(path, table, stats):
    """One pass for the final PAT's PMT PIDs, including PMTs before its PAT."""
    recent = {}
    for pid, _, sec in _packet_sections(path, set(table.programs.values()), stats):
        if sec[0] != 2 or not sec[5] & 1 or sec[6] or sec[7]:
            continue
        key = pid, sec[3:5]
        if recent.get(key) == sec:
            continue
        recent[key] = sec
        try:
            table._apply(pid, [sec])
        except ValueError:
            stats["syntax_pmt"] += 1
    return [
        dict(sid=k, pmt_pid=pid, pcr_pid=table.pmts[k]["pcr_pid"], pat_version=table.pat_version,
             pmt_version=table.pmts[k]["version"])
        for k, pid in sorted(table.programs.items()) if k in table.pmts
    ]


def read_ts(path):
    """Return checked SI observations from one TS file; all output is local/private.

    Packet indices are zero based. A repeated section for the same slot
    is collapsed only if its bytes are unchanged; a version change or
    same-version conflict remains visible in capture order.
    """
    table, stats = _psi.Tables(), Counter()
    networks, transports, stations, events, eit_sections, clocks = [], [], [], [], [], []
    local_onids = set()
    recent = {}
    for pid, pos, sec in _packet_sections(path, _FIXED_PIDS, stats):
        tid = sec[0]
        if not ((pid == 0x00 and tid == 0) or (pid == 0x10 and tid in (0x40, 0x41))
                or (pid == 0x11 and tid in (0x42, 0x46))
                or (pid == 0x12 and 0x4e <= tid <= 0x6f)
                or (pid == 0x14 and tid in (0x70, 0x73))):
            continue
        if tid not in (0x70, 0x73):
            if not sec[5] & 1:
                stats["not_current"] += 1
                continue
            if sec[6] > sec[7]:
                stats["section_number"] += 1
                continue
        if tid == 0:
            parts = table._table(pid, sec)
            if parts is not None:
                tsid = _u16(sec, 3)
                if table.tsid is not None and tsid != table.tsid:
                    raise ValueError("one capture must contain a single PAT TSID")
                try:
                    table._apply(pid, parts)
                except ValueError:
                    stats["syntax_pat"] += 1
            continue
        # For EIT the extension is SID, so include the target TSID/ONID.
        # SDT similarly needs the ONID in addition to the extension (TSID).
        key = (tid, sec[3:5], sec[6]) if tid not in (0x70, 0x73) else (tid,)
        if pid == 0x12:
            key += (sec[8:12],)
        if pid == 0x11:
            key += (sec[8:10],)
        if recent.get(key) == sec:
            continue
        recent[key] = sec
        try:
            if tid in (0x40, 0x41):
                network, rows = _network(sec, _header(sec, pos))
                networks.append(network)
                transports.extend(rows)
            elif tid in (0x42, 0x46):
                sdt, rows = _station(sec, _header(sec, pos))
                if sdt["actual"]:
                    local_onids.add((sdt["tsid"], sdt["onid"]))
                stations.extend(rows)
            elif 0x4e <= tid <= 0x6f:
                section, rows = _eit(sec, _header(sec, pos))
                eit_sections.append(section)
                events.extend(rows)
            else:
                clocks.append(_clock(sec, pos))
        except ValueError:
            stats[f"syntax_0x{tid:02x}"] += 1
    source_tsid = table.tsid
    local_onids.update((r["tsid"], r["onid"]) for r in transports if r["actual"])
    choices = {onid for tsid, onid in local_onids if tsid == source_tsid}
    onid_from = "sdt_or_nit_actual"
    # Some short recordings contain EIT actual but no NIT or SDT actual.
    if not choices:
        onid_from = "eit_actual"
        choices = {s["onid"] for s in eit_sections
                   if s["actual"] and s["tsid"] == source_tsid and s["sid"] in table.programs}
    source_onid = next(iter(choices)) if len(choices) == 1 else None
    if len(choices) > 1:
        stats["ambiguous_source_onid"] += 1

    def keep_actual(rows, count_key):
        valid = [r for r in rows if not r["actual"]
                 or (r["tsid"], r["onid"]) == (source_tsid, source_onid)]
        stats[count_key] += len(rows) - len(valid)
        return valid

    pm_stats = Counter()
    programs = _programs(path, table, pm_stats) if table.programs else []
    stats.update({f"pmt_{k}": v for k, v in pm_stats.items() if k != "packets"})
    stations = keep_actual(stations, "sdt_actual_identity_mismatch")
    events = keep_actual(events, "eit_actual_event_identity_mismatch")
    eit_sections = keep_actual(eit_sections, "eit_actual_section_identity_mismatch")
    crc_times = [c["jst"] for c in clocks if c["crc_verified"]]
    return dict(source_tsid=source_tsid, source_onid=source_onid,
                source_onid_from=onid_from if source_onid is not None else None,
                clock_jst=crc_times[-1] if crc_times else None, clocks=clocks,
                programs=programs, networks=networks, transports=transports,
                stations=stations, events=events, eit_sections=eit_sections,
                stats={k: v for k, v in stats.items() if v})
