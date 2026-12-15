"""CRC-checked PSI/SI and one-service TS extraction (Python 3.8, stdlib).

Create one Tables per physical TS_ID. feed() consumes exactly 188 bytes.
services() needs a complete current PAT and PMT; SDT names are optional.
ARIB display decoding is a subset; raw descriptor bytes remain available.
Selection rewrites PAT/SDT, keeps PMT/PCR/ES/CA. It does not decrypt or
reclock PES, and does not promise that the first video packet is a keyframe.
"""
import copy
import struct
from collections import Counter


def crc32(data):
    """CRC-32/MPEG-2: poly 0x04C11DB7, init FFFFFFFF, no reflected/final XOR."""
    crc = 0xffffffff
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)) & 0xffffffff
    return crc


def section(table_id, extension, version, body, number=0, last=0):
    length = 9 + len(body)
    if not 0 <= number <= last <= 255 or length > 1021:
        raise ValueError('invalid section size/number')
    # SDT's reserved_future_use bit is one; MPEG PAT/PMT/CAT use zero.
    flags = 0xf0 if table_id in (0x42, 0x46) else 0xb0
    data = bytes((table_id, flags | (length >> 8), length & 255))
    data += struct.pack('>HBBB', extension, 0xc1 | ((version & 31) << 1), number, last) + body
    return data + struct.pack('>I', crc32(data))


def packetize(pid, data, cc=0):
    """One section, stuffing and monotonically incrementing payload CC."""
    result = []
    start = True
    while data:
        capacity = 183 if start else 184
        chunk, data = data[:capacity], data[capacity:]
        head = bytes((0x47, (pid >> 8) | (0x40 if start else 0), pid & 255, 0x10 | cc))
        payload = (b'\0' if start else b'') + chunk
        result.append(head + payload + b'\xff' * (184-len(payload)))
        cc = (cc+1) & 15
        start = False
    return b''.join(result), cc


def _packet(data):
    if len(data) != 188 or data[0] != 0x47:
        raise ValueError('expected one 188-byte TS packet')
    pid = ((data[1] & 31) << 8) | data[2]
    afc = (data[3] >> 4) & 3
    if not afc:
        raise ValueError('reserved adaptation control')
    pos, discontinuity = 4, False
    if afc & 2:
        n = data[4]
        pos = 5+n
        if pos > 188 or (afc == 2 and pos != 188) or (afc == 3 and pos >= 188):
            raise ValueError('invalid adaptation length')
        discontinuity = bool(n and data[5] & 128)
    return pid, data[3] & 15, bool(data[1] & 64), (data[pos:] if afc & 1 else b''), discontinuity


class _Assembler:
    max_length = 1021

    def __init__(self, counters):
        self.buf = bytearray()
        self.cc = self.previous = None
        self.count = counters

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
            length = ((self.buf[1] & 15) << 8) | self.buf[2]
            if not self.buf[1] & 128 or not 9 <= length <= self.max_length:
                self.count['section_length'] += 1
                self.buf.clear()
                break
            end = 3+length
            if len(self.buf) < end:
                break
            sec = bytes(self.buf[:end])
            del self.buf[:end]
            if crc32(sec):
                self.count['crc'] += 1
            else:
                result.append(sec)
            if not new:
                self.buf.clear()  # pointer prefix finishes at most one old section
                break
        return result

    def feed(self, packet, fields):
        _, cc, start, payload, discontinuity = fields
        if discontinuity:
            self.buf.clear()
            self.cc = self.previous = None
        if packet[1] & 128 or packet[3] & 192:
            self.buf.clear()
            self.cc = self.previous = None
            self.count['transport_error'] += 1
            return []
        if not payload:
            return []
        if self.cc is not None:
            if cc == self.cc and packet == self.previous:
                self.count['duplicate'] += 1
                return []
            if cc != (self.cc+1) & 15:
                self.count['continuity'] += 1
                self.buf.clear()
        self.cc, self.previous = cc, packet
        if not start:
            return self._append(payload, False)
        pointer = payload[0]
        if pointer > len(payload)-1:
            self.count['pointer'] += 1
            self.buf.clear()
            return []
        result = self._append(payload[1:1+pointer], False)
        if self.buf:
            self.count['truncated'] += 1
        self.buf.clear()
        return result + self._append(payload[1+pointer:], True)


def _descriptors(data):
    result, pos = [], 0
    while pos < len(data):
        if pos+2 > len(data):
            raise ValueError('short descriptor header')
        tag, n = data[pos:pos+2]
        if pos+2+n > len(data):
            raise ValueError('short descriptor body')
        result.append((tag, data[pos+2:pos+2+n]))
        pos += 2+n
    return result


def _ca(descriptors):
    result = set()
    for tag, body in descriptors:
        if tag == 9:
            if len(body) < 4:
                raise ValueError('short CA descriptor')
            p = ((body[2] & 31) << 8) | body[3]
            if p != 8191:  # Japanese data services may carry the null-PID sentinel.
                result.add(p)
    return result


def decode_text(data, mode='arib'):
    """Return (display, complete). Unsupported gaiji/DRCS become U+FFFD.

    ARIB SI default G0=Kanji, G1=alphanumeric, G2=hiragana, G3=katakana.
    Explicit ASCII/UTF-8 is for non-ARIB fixtures, never inferred from bytes.
    """
    if mode != 'arib':
        if mode not in ('ascii', 'utf-8'):
            raise ValueError('text_mode must be arib, ascii or utf-8')
        text = data.decode(mode, errors='replace')
        return text, '\ufffd' not in text
    sets, gl, gr, ss = ['kanji', 'alpha', 'hira', 'kata'], 0, 2, None
    out, i, complete = [], 0, True
    finals = {0x42:'kanji', 0x4a:'alpha', 0x30:'hira', 0x31:'kata', 0x49:'half', 0x3b:'gaiji'}
    while i < len(data):
        b = data[i]
        i += 1
        if b == 0x1b:
            if i == len(data):
                complete = False
                break
            f = data[i]
            i += 1
            if f in (0x6e, 0x6f):
                gl = f-0x6c
            elif f in (0x7c, 0x7d, 0x7e):
                gr = 0x7f-f
            else:
                multi = f == 0x24
                if multi and i < len(data):
                    f, i = data[i], i+1
                target = 0
                if 0x28 <= f <= 0x2b:
                    target = f-0x28
                    if i >= len(data):
                        complete = False
                        break
                    f, i = data[i], i+1
                if f == 0x20 and i < len(data):
                    i += 1  # DRCS final; glyphs need a separately acquired dictionary
                    sets[target] = 'gaiji' if multi else 'unknown'
                else:
                    sets[target] = finals.get(f, 'gaiji' if multi else 'unknown')
            continue
        if b in (0x0e, 0x0f):
            gl = 1 if b == 0x0e else 0
            continue
        if b in (0x19, 0x1d):
            ss = 2 if b == 0x19 else 3
            continue
        if b in (0x88, 0x89, 0x8a):
            continue  # display-width normalization only, not caption rendering
        if b in (0x20, 0xa0):
            out.append(' ')
            continue
        if b == 0x0d:
            out.append('\n')
            continue
        if not (0x21 <= b <= 0x7e or 0xa1 <= b <= 0xfe):
            complete = False
            continue
        which = sets[gr if b >= 0x80 else (gl if ss is None else ss)]
        ss = None
        c = b & 0x7f
        try:
            if which in ('kanji', 'gaiji'):
                if i >= len(data):
                    raise ValueError('short Kanji')
                c2 = data[i] & 0x7f
                i += 1
                if which == 'gaiji' or not 0x21 <= c2 <= 0x7e:
                    raise ValueError('unsupported character')
                text = bytes((c|0x80, c2|0x80)).decode('euc_jp')
            elif which == 'alpha':
                text = '¥' if c == 0x5c else chr(c)
            elif which == 'half':
                if c > 0x5f:
                    raise ValueError('halfwidth character')
                text = chr(0xff61+c-0x21)
            elif which in ('hira', 'kata'):
                extra = {0x77:'ゝ' if which=='hira' else 'ヽ', 0x78:'ゞ' if which=='hira' else 'ヾ',
                         0x79:'ー',0x7a:'。',0x7b:'「',0x7c:'」',0x7d:'、',0x7e:'・'}
                text = extra[c] if c in extra else bytes((0xa4 if which=='hira' else 0xa5,c|128)).decode('euc_jp')
            else:
                raise ValueError('unsupported set')
            out.append(text)
        except (ValueError, UnicodeError):
            out.append('\ufffd')
            complete = False
    return ''.join(out), complete


class Tables:
    def __init__(self, text_mode='arib'):
        decode_text(b'', text_mode)
        self.text_mode = text_mode
        self.tsid = None
        self.stats = Counter()
        self.programs, self.pmts, self.sdt = {}, {}, {}
        self.pat_version, self.sdt_version, self.onid = 0, 0, None
        self.cat, self.emm_pids = (), set()
        self._assemblers, self._pending = {}, {}

    def _table(self, pid, sec):
        if not sec[5] & 1 or sec[6] > sec[7]:
            return None
        key = pid, sec[0], int.from_bytes(sec[3:5], 'big')
        version = (sec[5] >> 1) & 31
        header, parts = self._pending.get(key, ((None, None), {}))
        if header != (version, sec[7]):
            header, parts = (version, sec[7]), {}
        parts[sec[6]] = sec
        self._pending[key] = header, parts
        if len(parts) == sec[7]+1:
            return [parts[i] for i in range(sec[7]+1)]
        return None

    def feed(self, packet):
        fields = _packet(packet)
        pid = fields[0]
        if pid not in (0,1,17) and pid not in self.programs.values():
            return
        assembler = self._assemblers.setdefault(pid, _Assembler(self.stats))
        for sec in assembler.feed(packet, fields):
            table_id = sec[0]
            if not ((pid==0 and table_id==0) or (pid==1 and table_id==1) or
                    (pid==17 and table_id==0x42) or (pid in self.programs.values() and table_id==2)):
                continue
            parts = self._table(pid, sec)
            if parts is None:
                continue
            try:
                self._apply(pid, parts)
            except ValueError:
                self.stats['syntax'] += 1

    def _apply(self, pid, parts):
        sec = parts[0]
        tid, extension, version = sec[0], int.from_bytes(sec[3:5],'big'), (sec[5]>>1)&31
        if tid == 0:
            programs = {}
            for p in parts:
                body = p[8:-4]
                if len(body)%4:
                    raise ValueError('PAT loop')
                for sid, pmt in struct.iter_unpack('>HH', body):
                    if sid:
                        if sid in programs or (pmt & 8191) < 0x10 or pmt & 8191 == 8191:
                            raise ValueError('PAT program')
                        programs[sid] = pmt & 8191
            if self.tsid != extension:
                self.pmts, self.sdt, self.cat, self.emm_pids = {}, {}, (), set()
                self.onid = None
            self.pmts = {s:p for s,p in self.pmts.items() if programs.get(s)==self.programs.get(s)}
            self.programs, self.tsid, self.pat_version = programs, extension, version
            keep = {0,1,17} | set(programs.values())
            self._assemblers = {p:a for p,a in self._assemblers.items() if p in keep}
            self._pending = {k:v for k,v in self._pending.items() if k[0] in keep and
                             (k[1] not in (0,0x42) or k[2]==extension)}
        elif tid == 2:
            if len(parts)!=1 or self.programs.get(extension)!=pid:
                raise ValueError('PMT programme or section')
            body = sec[8:-4]
            if len(body)<4:
                raise ValueError('PMT header')
            pcr, n = struct.unpack_from('>HH', body)
            n &= 4095
            if n+4>len(body):
                raise ValueError('PMT descriptors')
            ca = _ca(_descriptors(body[4:4+n]))
            streams, pos = [], 4+n
            while pos<len(body):
                if pos+5>len(body):
                    raise ValueError('PMT stream')
                typ, ep, size = struct.unpack_from('>BHH', body,pos)
                size &= 4095
                if pos+5+size>len(body):
                    raise ValueError('PMT ES descriptors')
                ca |= _ca(_descriptors(body[pos+5:pos+5+size]))
                streams.append(dict(pid=ep&8191, stream_type=typ))
                pos += 5+size
            self.pmts[extension] = dict(section=sec,pcr_pid=pcr&8191,streams=streams,
                                        ca_pids=sorted(ca),version=version)
        elif tid == 1:
            ca = set()
            for p in parts:
                ca |= _ca(_descriptors(p[8:-4]))
            self.cat, self.emm_pids = tuple(parts), ca
        elif tid == 0x42:
            if self.tsid is None or extension!=self.tsid:
                return
            entries, onid = {}, None
            for p in parts:
                body = p[8:-4]
                if len(body)<3:
                    raise ValueError('SDT header')
                this_onid=int.from_bytes(body[:2],'big')
                if onid is not None and this_onid!=onid:
                    raise ValueError('SDT ONID')
                onid, pos = this_onid, 3
                while pos<len(body):
                    if pos+5>len(body):
                        raise ValueError('SDT entry')
                    sid=int.from_bytes(body[pos:pos+2],'big')
                    n=((body[pos+3]&15)<<8)|body[pos+4]
                    if pos+5+n>len(body) or sid in entries:
                        raise ValueError('SDT descriptor loop')
                    item=dict(raw=body[pos:pos+5+n],scrambled=bool(body[pos+3]&16),
                              running_status=body[pos+3]>>5)
                    for tag,b in _descriptors(body[pos+5:pos+5+n]):
                        if tag==0x48:
                            if len(b)<3 or 2+b[1]>=len(b):
                                raise ValueError('service descriptor')
                            k=2+b[1]
                            if k+1+b[k]!=len(b):
                                raise ValueError('service name size')
                            item.update(service_type=b[0],provider_raw=b[2:k],name_raw=b[k+1:])
                    entries[sid]=item
                    pos+=5+n
            self.sdt,self.onid,self.sdt_version=entries,onid,version

    def services(self):
        result=[]
        for sid,pmt_pid in sorted(self.programs.items()):
            if sid not in self.pmts:
                continue
            p=self.pmts[sid]
            si=self.sdt.get(sid,{})
            name,ok=decode_text(si.get('name_raw',b''),self.text_mode)
            provider,pok=decode_text(si.get('provider_raw',b''),self.text_mode)
            result.append(dict(service_id=sid,tsid=self.tsid,original_network_id=self.onid,
                pmt_pid=pmt_pid,pcr_pid=p['pcr_pid'],streams=copy.deepcopy(p['streams']),
                ca_pids=p['ca_pids'][:],scrambled=bool(si.get('scrambled') or p['ca_pids']),
                name=name or 'Service {}'.format(sid),provider=provider,
                name_complete=bool(name) and ok,provider_complete=pok,
                name_raw=si.get('name_raw',b'').hex(),provider_raw=si.get('provider_raw',b'').hex(),
                name_encoding=self.text_mode,service_type=si.get('service_type'),
                pat_version=self.pat_version,pmt_version=p['version']))
        return result

    def select(self, service_id):
        if service_id not in self.pmts or service_id not in self.programs:
            raise ValueError('service has no current complete PAT/PMT')
        return Selector(self,service_id)


class ServiceChanged(RuntimeError):
    pass


class Selector:
    def __init__(self,tables,service_id):
        self.tables=copy.deepcopy(tables)
        self.tables._assemblers={}  # new recording begins on a new packet boundary
        self.sid,self.tsid=service_id,tables.tsid
        self._cc,self._signature={},None
        self.input_packets=self.output_packets=0

    def _psi(self,pid,data):
        out,self._cc[pid]=packetize(pid,data,self._cc.get(pid,0))
        return out

    def feed(self,packet):
        pid,_,start,_,_= _packet(packet)
        self.input_packets+=1
        self.tables.feed(packet)
        t=self.tables
        if t.tsid!=self.tsid or self.sid not in t.programs:
            raise ServiceChanged('PAT removed or moved the selected programme; rescan')
        if self.sid not in t.pmts:
            return b''  # PID remap: wait for the corresponding complete PMT
        p=t.pmts[self.sid]
        si=t.sdt.get(self.sid)
        signature=(t.pat_version,t.programs[self.sid],p['section'],t.cat,
                   None if si is None else si['raw'],t.onid,t.sdt_version)
        output=b''
        if signature!=self._signature or (pid==0 and start):
            output+=self._psi(0,section(0,t.tsid,t.pat_version,
                       struct.pack('>HH',self.sid,0xe000|t.programs[self.sid])))
            output+=self._psi(t.programs[self.sid],p['section'])
            if si is not None:
                output+=self._psi(17,section(0x42,t.tsid,t.sdt_version,
                         struct.pack('>HB',t.onid,255)+si['raw']))
            for cat in t.cat:
                output+=self._psi(1,cat)
            self._signature=signature
        allowed={s['pid'] for s in p['streams']} | set(p['ca_pids']) | t.emm_pids
        if p['pcr_pid']!=8191:
            allowed.add(p['pcr_pid'])
        # PSI is regenerated above, never forwarded with conflicting CC.
        allowed-={0,1,17,t.programs[self.sid],8191}
        if pid in allowed and not packet[1]&128:
            output+=packet
        self.output_packets+=len(output)//188
        return output
