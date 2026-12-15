"""188-byte TS observatory. Inspect transport headers, never card secrets or keys."""
from collections import Counter, defaultdict
from html import escape
from importlib.util import module_from_spec, spec_from_file_location
from itertools import zip_longest
import json
import math
from pathlib import Path
from .carousel import Carousel

if Path(__file__).with_name('_psi.py').is_file():
    from . import _psi as psi
else:  # Development tree: share the same CRC-checked parser, not a second copy.
    _source = Path(__file__).resolve().parents[2] / 'tuner' / 'psi.py'
    _spec = spec_from_file_location('_yuri_psi', _source)
    psi = module_from_spec(_spec)
    _spec.loader.exec_module(psi)


_PACKET = 188
_MBIT = _PACKET * 8 / 1e6
_CLOCK = 27_000_000
_WRAP = (1 << 33) * 300
_AV = ('video', 'audio')


def _packets(data):
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError('feed() expects aligned TS bytes')
    if not isinstance(data, bytes):
        data = bytes(data)
    if len(data) % _PACKET:
        raise ValueError('incomplete 188-byte TS packet; check alignment and file length')
    for pos in range(0, len(data), _PACKET):
        yield data[pos:pos+_PACKET]


def _read(source):
    if isinstance(source, (bytes, bytearray, memoryview)):
        yield from _packets(source)
    else:
        with Path(source).open('rb') as stream:
            for data in iter(lambda: stream.read(512 * _PACKET), b''):
                yield from _packets(data)


class _Clock:
    """One PCR timeline per PID, including PCRs seen before the first valid PMT."""
    def __init__(self):
        self.first = self.last = self.previous = None
        self.count = self.ticks = self.gap = self.breaks = 0

    def observe(self, p, index, discontinuity):
        if discontinuity and self.count:
            self.breaks += 1
            self.previous = None
        if not p[4] or not p[5] & 0x10:
            return
        ext = ((p[10] & 1) << 8) | p[11]
        if p[4] < 7 or ext >= 300:
            self.breaks += 1
            return
        now = (int.from_bytes(p[6:11], 'big') >> 7) * 300 + ext
        if self.previous is not None:
            step = (now - self.previous) % _WRAP
            if step > _CLOCK:  # includes backwards jumps; never bridge long holes
                self.breaks += 1
            self.ticks += step
            self.gap = max(step, self.gap)
        else:
            self.first = index
        self.last, self.previous = index, now
        self.count += 1

    def metrics(self):
        valid = not self.breaks and self.ticks > 0
        duration = self.ticks / _CLOCK if valid else None
        return dict(pcr_count=self.count, pcr_breaks=self.breaks, pcr_duration_s=duration,
                    pcr_max_gap_s=self.gap / _CLOCK if valid else None,
                    bitrate_mbps=(self.last-self.first) * _MBIT / duration if valid else None)


def _role(stream_type):
    if stream_type in (1, 2, 0x1b, 0x24):
        return 'video'
    if stream_type in (3, 4, 0x0f, 0x11):
        return 'audio'
    return 'data'


def _summarize(sid, tsid, programs, pcr_pid, counters, roles, timing, psi_errors):
    totals = Counter()
    for row in counters.values():
        totals.update(row)
    rate = timing['bitrate_mbps']
    rows = []
    for pid in sorted(set(counters) | roles.keys()):
        counts = counters.get(pid, Counter())
        row = {k: counts[k] for k in ('packets', 'cc', 'tei', 'duplicates', 'encrypted')}
        rows.append(dict(pid=pid, role=roles.get(pid, 'other'), **row,
                         bitrate_mbps=rate*row['packets']/totals['packets'] if rate else None))
    av = [r for r in rows if r['role'] in _AV]
    return dict(sid=sid, tsid=tsid, programs=programs, pids=rows, pcr_pid=pcr_pid, **timing,
                av_packets=sum(r['packets'] for r in av),
                av_encrypted=sum(r['encrypted'] for r in av) if av else None,
                psi_errors=psi_errors, packets=totals['packets'], encrypted=totals['encrypted'],
                cc=totals['cc'], tei=totals['tei'], duplicates=totals['duplicates'])


class _DataSections(psi._Assembler):
    max_length = 4093  # DSM-CC long sections, not PAT/PMT


class Transport:
    """Accumulate a single tuning session. feed() accepts one or more complete packets."""
    def __init__(self, sid=151):
        if not isinstance(sid, int) or isinstance(sid, bool) or not 1 <= sid <= 65535:
            raise ValueError('SID must be an integer in 1..65535')
        self.sid = sid
        self._tables = psi.Tables()
        self._counts = defaultdict(Counter)
        self._previous = {}
        self._clock = defaultdict(_Clock)
        self._index = 0
        self._mapping = None
        self.carousel = Carousel()
        self._data = {}

    def _packet(self, p):
        fields = psi._packet(p)
        pid, cc, _, payload, reset = fields
        self._index += 1
        counts = self._counts[pid]
        counts['packets'] += 1
        if p[3] & 192:
            counts['encrypted'] += 1
        t = self._tables
        if pid in (0, 1, 17) or pid in t.programs.values():
            old = t.tsid
            t.feed(p)
            if old is not None and old != t.tsid:
                raise ValueError('TS_ID changed; start a new Transport for this tune')
            program = t.pmts.get(self.sid)
            if program:
                mapping = (t.programs[self.sid], program['pcr_pid'], program['streams'],
                           program['ca_pids'])
                if self._mapping and mapping != self._mapping:
                    raise ValueError('service mapping changed; split the capture')
                if self._mapping is None:
                    self._data = {es['pid']: _DataSections(self.carousel.counts)
                                  for es in program['streams'] if es['stream_type']==13}
                self._mapping = mapping
            elif self._mapping:
                raise ValueError('service disappeared; start a new Transport')
        if pid in self._data:
            if p[3] & 192:
                # Encryption is not a transport failure. Do not join sections across it.
                self._data[pid] = _DataSections(self.carousel.counts)
            else:
                for section in self._data[pid].feed(p, fields):
                    self.carousel.section(pid, section)
        if reset or p[1] & 128:
            self._previous.pop(pid, None)
        if p[1] & 128:
            counts['tei'] += 1
            return
        if pid == 0x1fff:
            return
        # Same CC policy as service/mux.hpp: adaptation-only holds its CC.
        prev = self._previous.get(pid)
        if prev is not None:
            if payload and p == prev:
                counts['duplicates'] += 1
                return
            if cc != ((prev[3] + bool(payload)) & 15):
                counts['cc'] += 1
        self._previous[pid] = p
        if p[3] & 32 and (reset or (p[4] and p[5] & 0x10)):
            self._clock[pid].observe(p, self._index, reset)

    def feed(self, data):
        """Add aligned TS bytes. Returns self, so a one-batch probe can use .feed(...).report()."""
        for p in _packets(data):
            self._packet(p)
        return self

    def report(self):
        """JSON-ready snapshot. Overall counts cover all PIDs; av_* cover this SID only."""
        t = self._tables
        roles = {pid: role for pid, role in ((0, 'pat'), (1, 'cat'), (17, 'sdt'),
                                              (8191, 'null')) if pid in self._counts}
        pcr = None
        if self._mapping:
            pmt, pcr, streams, ca = self._mapping
            roles[pmt] = 'pmt'
            if pcr == 8191:
                pcr = None
            else:
                roles[pcr] = 'pcr'
            roles.update({pid: 'ecm' for pid in ca})
            roles.update({s['pid']: _role(s['stream_type']) for s in streams})
        report = _summarize(self.sid, t.tsid, sorted(t.programs), pcr, self._counts, roles,
                            self._clock.get(pcr, _Clock()).metrics(), dict(t.stats))
        if self._data:
            report['carousel'] = dict(self.carousel.report(), pids=sorted(self._data),
                                      scrambled=sum(self._counts[pid]['encrypted'] for pid in self._data))
        return report


def analyze(source, sid=151):
    """Read one .ts path or bytes object without retaining the capture."""
    stats = Transport(sid)
    for packet in _read(source):
        stats._packet(packet)
    return stats.report()


def _pair(before, after, mismatch=False, unchanged=None, elapsed_s=None):
    # Require the same transport sequence, complete PSI and measurable PCR. A
    # filter, packet drop or remux changes the denominator: do not report a gain.
    matched = False
    if not after:
        status = 'unpaired'
    elif mismatch:
        status = 'mismatch'
    elif (not before['av_packets'] or not before['pcr_duration_s'] or
          before['tsid'] is None or after['tsid'] != before['tsid'] or
          after['av_packets'] != before['av_packets'] or
          after['pcr_duration_s'] != before['pcr_duration_s']):
        status = 'unknown'
    else:
        matched = True
        av = [r['pid'] for r in before['pids'] if r['role'] in _AV]
        if not before['av_encrypted']:
            status = 'no_encrypted_av'
        elif after['av_encrypted']:
            status = 'residual'
        elif any(pid in (unchanged or ()) for pid in av):
            status = 'flag_only'
        else:
            status = 'clear_flags'
    elapsed = elapsed_s if matched else None
    return dict(before=before, after=after, status=status, matched=matched,
                elapsed_s=elapsed, throughput_mbps=before['packets']*_MBIT/elapsed if elapsed else None,
                media_speed=before['pcr_duration_s']/elapsed if elapsed else None)


def _playback(path, after, report):
    """Only associate a single known mpv run with an aligned file and both media PIDs."""
    if not isinstance(after, (str, Path)) or not report.get('matched'):
        raise ValueError('playback requires a matched file pair')
    log = json.loads(Path(path).read_text(encoding='utf-8'))
    records = log.get('telemetry', [])
    if len(records) != 1 or log.get('mpv_exit') != 0:
        raise ValueError('expected one successful mpv telemetry record')
    row = records[0]
    roles = {r['pid']: r['role'] for r in report['after']['pids'] if r['packets']}
    if (Path(row.get('file', '')).name != Path(after).name or
            any(roles.get(row.get(f'current-tracks/{role}/src-id')) != role for role in _AV)):
        raise ValueError('mpv filename or selected media PIDs differ')
    return dict(width=row['video-params/w'], height=row['video-params/h'],
                decoder_drops=row['decoder-frame-drop-count'],
                peak_abs_avsync_ms=row['peak_abs_avsync_s']*1000)


def compare(before, after=None, sid=151, elapsed_s=None, *, playback_log=None):
    """Compare aligned local captures. elapsed_s is an external processing time, not PCR."""
    if elapsed_s is not None and (not math.isfinite(elapsed_s) or elapsed_s <= 0):
        raise ValueError('elapsed_s must be a positive finite duration')
    if after is None:
        if playback_log is not None:
            raise ValueError('supply the output TS before adding playback data')
        return _pair(analyze(before, sid), None)
    src, dst = Transport(sid), Transport(sid)
    mismatch = False
    unchanged = set()
    for a, b in zip_longest(_read(before), _read(after)):
        if a:
            src._packet(a)
        if b:
            dst._packet(b)
        if not a or not b:
            mismatch = True
        elif a != b:
            end = 5+a[4] if a[3] & 32 else 4
            if (not a[3] & 192 or a[:3] != b[:3] or (a[3] ^ b[3]) & 63 or
                    a[4:end] != b[4:end]):
                mismatch = True
            elif not b[3] & 192 and a[end:] == b[end:]:
                unchanged.add(((a[1] & 31) << 8) | a[2])
    result = _pair(src.report(), dst.report(), mismatch, unchanged, elapsed_s)
    if playback_log is not None:
        result['playback'] = _playback(playback_log, after, result)
    return result


def demo():
    """Measured, anonymised SID 151 archive summary. No TS or card data shipped."""
    rows = ((0, 'pat', 302, 0), (17, 'sdt', 276, 0), (257, 'pmt', 302, 0),
            (273, 'pcr', 455, 0), (289, 'ecm', 300, 0), (320, 'video', 285683, 285683),
            (321, 'audio', 4001, 4001), (326, 'data', 30, 0), (1240, 'data', 599, 599),
            (1241, 'data', 599, 599), (1242, 'data', 0, 0), (1243, 'data', 15963, 15963),
            (1244, 'data', 6146, 6146))

    def sample(output):
        roles = {pid: role for pid, role, _, _ in rows}
        counts = {pid: Counter(packets=n, encrypted=0 if output else e)
                  for pid, _, n, e in rows}
        duration = (2460004131347 - 2459194997640) / _CLOCK
        timing = dict(pcr_count=455, pcr_breaks=0, pcr_duration_s=duration,
                      pcr_max_gap_s=0.06642159259259259,
                      bitrate_mbps=(314290-96)*_MBIT/duration)
        result = _summarize(151, 0x4010, [151], 273, counts, roles, timing, {})
        result['carousel'] = dict(pids=list(range(1240,1245)), scrambled=0 if output else 23307,
                                  counts=dict(dii=962, ddb=958) if output else {},
                                  announced=24 if output else 0, completed=24 if output else 0,
                                  bytes=2650802 if output else 0)
        return result

    return dict(_pair(sample(False), sample(True)), source='archive', decode_warnings=True,
                playback=dict(width=1440, height=1080, decoder_drops=0, peak_abs_avsync_ms=2.973))


class _Panel:
    def __init__(self, markup):
        self.markup = markup

    def _repr_html_(self):
        return self.markup


def panel(report, lang='zh'):
    """Notebook view for a report or a comparison. No scripts or external requests."""
    if lang not in ('zh', 'en'):
        raise ValueError("lang must be 'zh' or 'en'")

    def tr(zh, en):
        return zh if lang == 'zh' else en

    def value(n, spec=','):
        return '—' if n is None else escape(format(n, spec))

    r = report.get('before', report)
    out = report.get('after') if report.get('matched') else None
    post = {row['pid']: row for row in out['pids']} if out else {}
    title = tr('历史实录 · 单节目', 'Archived recording · one service') if (
        report.get('source') == 'archive') else tr('传输流分析', 'Transport analysis')
    lines = [f'<section style="font:14px/1.55 system-ui;color:#193648;background:#f6fafb;'
             f'border-left:4px solid #14776e;padding:15px;max-width:930px">'
             f'<strong>{title} &nbsp;·&nbsp; SID {value(r["sid"],"d")} &nbsp;·&nbsp; '
             f'TS_ID {value(r["tsid"],"#06X").replace("0X","0x")}</strong>']
    cards = [(tr('输入包数', 'Input packets'), value(r['packets'])),
             ('PCR · s', value(r['pcr_duration_s'], '.3f')),
             ('TS · Mb/s', value(r['bitrate_mbps'], '.3f')),
             ('CC / TEI', value(r['cc']) + ' / ' + value(r['tei']))]
    lines.append('<div style="display:flex;flex-wrap:wrap;gap:8px;margin:10px 0">')
    for label, number in cards:
        lines.append(f'<div style="background:#fff;padding:8px 12px;flex:1 1 110px">'
                     f'{label}<div style="font-size:20px;font-weight:600">{number}</div></div>')
    lines.append('</div>')
    if r['av_packets']:
        legend = []
        lines.append('<div style="display:flex;height:10px;border-radius:5px;overflow:hidden">')
        for group, label, color in (
                ('video', tr('视频', 'Video'), '#14776e'),
                ('audio', tr('音频', 'Audio'), '#b24616'),
                ('rest', tr('其余', 'Rest'), '#507398')):
            n = sum(row['packets'] for row in r['pids']
                    if (row['role'] if row['role'] in _AV else 'rest') == group)
            share = n / r['packets']
            lines.append(f'<span style="width:{share:.5%};background:{color}"></span>')
            legend.append(f'<span style="color:{color}">■ {label} {share:.1%}</span>')
        lines.append('</div><div style="margin:4px 0 10px">' + ' &nbsp; '.join(legend) + '</div>')

    def change(n, m):
        return value(n) + (' → ' + value(m) if out else '')

    lines.append('<b>' + tr('带加扰标志的包', 'Packets with scrambling flags') + '</b> · A/V '
                 + change(r['av_encrypted'], out and out['av_encrypted']) + ' · '
                 + tr('全部 ', 'All ') + change(r['encrypted'], out and out['encrypted']))
    if 'status' in report:
        notes = {
            'unpaired': tr('缺少处理后样本，无法比较。', 'No output sample to compare.'),
            'mismatch': tr('包序列不一致，不能比较。', 'Packet sequences differ; comparison withheld.'),
            'unknown': tr('缺少有效 PSI、音视频或连续 PCR。', 'Need valid PSI, A/V and continuous PCR.'),
            'no_encrypted_av': tr('输入音视频没有加扰标志。', 'No scrambled A/V flags in the input.'),
            'residual': tr('仍有音视频包带加扰标志。', 'Some output A/V packets still have flags.'),
            'flag_only': tr('有包只改了标志，载荷没变。', 'Some A/V flags changed without payload changes.'),
            'clear_flags': tr('音视频标志已清；播放需另验。', 'A/V flags cleared; verify playback separately.'),
        }
        lines.append('<div>' + notes[report['status']] + '</div>')
        if out:
            lines.append(tr('处理吞吐 ', 'Processing throughput ') +
                         (value(report['throughput_mbps'], '.2f') + ' Mb/s · '
                          + value(report['media_speed'], '.2f') + '×'
                          if report['elapsed_s'] else tr('未计时', 'not timed')))
    elif not r['av_packets']:
        lines.append('<div>' + tr('尚未识别该 SID 的音视频。', 'No A/V identified for this SID yet.') + '</div>')
    if r['psi_errors'] or r['pcr_breaks'] or r['duplicates']:
        lines.append('<div style="color:#994506">PSI: ' + escape(str(r['psi_errors'])) +
                     ' · PCR Δ: ' + value(r['pcr_breaks']) + ' · '
                     + tr('重复 ', 'Duplicates ') + value(r['duplicates']) + '</div>')
    if 'playback' in report:
        p = report['playback']
        lines.append(f'<div>mpv · {value(p["width"],"d")}×{value(p["height"],"d")} · '
                     + tr('解码丢帧 ', 'Decoder drops ') + value(p['decoder_drops']) + ' · '
                     + tr('音画偏差峰值 ', 'Peak |A/V| ') + value(p['peak_abs_avsync_ms'], '.3f') + ' ms</div>')
    if report.get('decode_warnings'):
        lines.append('<div style="color:#994506">' +
                     tr('同一文件另经 FFmpeg 解码，音视频均有告警。',
                        'Separate FFmpeg decode of this file reported video and audio warnings.') + '</div>')
    lines.append('<div style="overflow-x:auto"><table style="width:100%;margin:10px 0;'
                 'color:#193648;background:white;text-align:right"><thead><tr>')
    for h in ('PID', tr('用途', 'Role'), tr('包数', 'Packets'), '≈ Mb/s', 'CC / TEI',
              tr('加扰标志', 'Flagged')):
        lines.append(f'<th style="text-align:right;padding:6px">{h}</th>')
    lines.append('</tr></thead><tbody>')
    priority = {'video': 0, 'audio': 1, 'pcr': 2}
    ordered = sorted(r['pids'], key=lambda x: (priority.get(x['role'], 3), -x['packets']))
    for row in ordered[:24]:
        pid, role = row['pid'], row['role']
        role = {'video': tr('视频', 'Video'), 'audio': tr('音频', 'Audio'),
                'data': tr('数据', 'Data'), 'other': tr('其他', 'Other')}.get(role, role.upper())
        color = '#e1f4f0' if row['role'] in _AV else '#fff'
        lines.append(f'<tr style="background:{color}">')
        for field in (f'0x{pid:04X}', escape(role), value(row['packets']),
                      value(row['bitrate_mbps'], '.3f'), value(row['cc'])+' / '+value(row['tei']),
                      change(row['encrypted'], post.get(pid, {}).get('encrypted'))):
            lines.append(f'<td style="text-align:right;padding:5px 6px">{field}</td>')
        lines.append('</tr>')
    lines.append('</tbody></table></div>')
    if len(ordered) > 24:
        lines.append(tr('只列前 24 行，完整数据见 pids。', 'First 24 rows; see pids for all.'))
    lines.append('</section>')
    return _Panel(''.join(lines))
