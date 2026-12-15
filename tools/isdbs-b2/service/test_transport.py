"""Offline regression only. Missing local recordings skip the two archive tests."""
import json
from pathlib import Path
import unittest

from yurituner.transport import Transport, analyze, compare, demo, panel, psi


DATA = Path(__file__).resolve().parents[3] / 'analysis/isdbs-b2/yuri-b2b-cfo-online-01'
LONG = DATA / 'long151-39e56df3'
SHORT = DATA / 'live-4d2bff11f4f7/windows-ts-2a4a9347'


def pat(tsid=0x4010):
    return psi.packetize(0, psi.section(0, tsid, 0, b'\x00\x97\xe1\x01'))[0]


def pmt(video=0x40):
    body = b'\xe1\x11\xf0\x00\x02\xe1' + bytes([video]) + b'\xf0\x00\x0f\xe1\x41\xf0\x00'
    return psi.packetize(257, psi.section(2, 151, 0, body))[0]


def media(pid=320, cc=0, flag=True, fill=0x12, tei=False):
    header = (0x47, (pid >> 8) | (128 if tei else 0), pid & 255, 0x10 | (128 if flag else 0) | cc)
    return bytes(header) + bytes([fill]) * 184


def pcr(ticks, reset=False, cc=0):
    base, ext = divmod(ticks % ((1 << 33)*300), 300)
    stamp = ((base << 15) | (63 << 9) | ext).to_bytes(6, 'big')
    return bytes((0x47, 1, 17, 0x20 | cc, 183, 0x10 | (128 if reset else 0))) + stamp + b'\xff'*176


def fixture(flag=True, fill=0x12):
    return (pat()+pmt()+pcr(-101)+media(flag=flag, fill=fill)+
            media(321, flag=flag, fill=fill)+pcr(2_700_000-101))


class CaptureTests(unittest.TestCase):
    def test_carousel_reassembly_and_generation(self):
        import struct
        from yurituner.carousel import Carousel
        rx = Carousel()
        def section(code, body, download=1):
            header = struct.pack(">BBHIBBH",17,3,code,download,255,0,len(body))
            rx.section(50,psi.section(59 if code==4098 else 60,1,0,header+body))
        def announce(version):
            section(4098,struct.pack(">IH12xHHIBBH",1,4,1,42,6,version,0,0))
        def block(index, payload):
            section(4099,struct.pack(">HBBH",42,1,255,index)+payload)
        announce(1)
        block(1,b"ef")
        block(1,b"ef")
        self.assertEqual(rx.report()["completed"],0)
        block(0,b"abcd")
        self.assertEqual(rx.complete[50][42],b"abcdef")
        announce(2)
        block(0,b"abcd")
        self.assertEqual(rx.report()["bytes"],0)
        self.assertEqual(rx.counts["stale"],1)
        section(4098,b"short")
        self.assertEqual(rx.counts["malformed"],1)

    def test_batched_data_and_pcr_wrap(self):
        data = fixture()
        reader = Transport(sid=151)
        self.assertIsNone(reader.feed(data[:188]).report()['av_encrypted'])
        reader.feed(memoryview(data)[188:188*3]).feed(bytearray(data[188*3:]))
        actual = reader.report()
        self.assertEqual(actual, analyze(data))
        self.assertEqual((actual['cc'], actual['tei'], actual['pcr_breaks']), (0, 0, 0))
        self.assertEqual((actual['pcr_count'], actual['av_packets'], actual['encrypted']), (2, 2, 2))
        self.assertAlmostEqual(actual['pcr_duration_s'], .1)
        self.assertAlmostEqual(actual['bitrate_mbps'], 3*188*8/.1/1e6)
        self.assertEqual({r['pid']: r['role'] for r in actual['pids']},
                         {0:'pat', 257:'pmt', 273:'pcr', 320:'video', 321:'audio'})

    def test_cc_and_tei_same_as_service(self):
        data = (media(cc=15)+media(cc=0)+media(cc=0)+media(cc=3)+media(cc=4, tei=True)+
                media(cc=13)+media(8191, cc=2)+media(8191, cc=9))
        actual = analyze(data)
        self.assertEqual((actual['cc'], actual['duplicates'], actual['tei']), (1, 1, 1))
        self.assertEqual(analyze(pcr(0)+pcr(1, cc=2))['cc'], 1)
        self.assertEqual(analyze(pcr(0)+pcr(1, cc=2, reset=True))['cc'], 0)

    def test_reject_mapping_changes(self):
        for change in (pat(0x4011), pmt(video=0x42)):
            with self.assertRaises(ValueError):
                analyze(fixture()+change)

    def test_timeline_breaks_withhold_bitrate(self):
        for fragment in (pcr(0)+pcr(123, reset=True), pcr(100)+pcr(99), pcr(0)+pcr(27_000_001)):
            actual = analyze(pat()+pmt()+fragment)
            self.assertEqual(actual['pcr_breaks'], 1)
            self.assertIsNone(actual['bitrate_mbps'])
            self.assertIsNone(actual['pcr_duration_s'])

    def test_unknown_sid_corrupt_psi_or_malformed_packets(self):
        corrupt = bytearray(fixture())
        corrupt[15] ^= 1
        self.assertEqual(analyze(corrupt)['psi_errors'], {'crc':1})
        self.assertEqual(compare(corrupt, corrupt)['status'], 'unknown')
        self.assertEqual(compare(fixture(), fixture(), sid=152)['status'], 'unknown')
        for invalid in (fixture()[:-1], bytes(188), b'G'+bytes(187)):
            with self.assertRaises(ValueError):
                analyze(invalid)
        with self.assertRaises(ValueError):
            Transport(sid=0)

    def test_no_unearned_comparison(self):
        data, output = fixture(), fixture(False, 0x34)
        self.assertEqual(compare(data)['status'], 'unpaired')
        self.assertEqual(compare(data, data)['status'], 'residual')
        self.assertEqual(compare(data, fixture(False))['status'], 'flag_only')
        self.assertEqual(compare(output, output)['status'], 'no_encrypted_av')
        with self.assertRaises(ValueError):
            compare(data, output, playback_log='mpv.json')
        for wrong in (output[:-188], output[:-188]+pcr(2_700_001), pat(0x4011)+output[188:],
                      output[:188*3]+media(cc=4)+output[188*4:]):
            result = compare(data, wrong, elapsed_s=.5)
            self.assertFalse(result['matched'])
            self.assertEqual(result['status'], 'mismatch')
            self.assertIsNone(result['throughput_mbps'])

    def test_throughput_uses_external_time(self):
        data, output = fixture(), fixture(False, 0x34)
        self.assertIsNone(compare(data, output)['throughput_mbps'])
        measured = compare(data, output, elapsed_s=.05)
        self.assertEqual(measured['status'], 'clear_flags')
        self.assertAlmostEqual(measured['media_speed'], 2.)
        self.assertAlmostEqual(measured['throughput_mbps'], len(data)*8/.05/1e6)
        for elapsed in (0, -1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                compare(data, output, elapsed_s=elapsed)

    def test_english_and_chinese_views(self):
        for lang in ('zh', 'en'):
            for report in (analyze(b''), analyze(fixture()), demo(),
                           compare(fixture()), compare(fixture(), b'')):
                markup = panel(report, lang)._repr_html_()
                self.assertIn('SID 151', markup)
                self.assertNotIn('<script', markup)
                self.assertNotIn('None', markup)
        self.assertIn('289,684 → 0', panel(demo())._repr_html_())
        self.assertIn('not timed', panel(demo(), 'en')._repr_html_())
        self.assertIn('FFmpeg', panel(demo(), 'zh')._repr_html_())
        self.assertIn('不能比较', panel(compare(fixture(), b''))._repr_html_())


class ArchiveTests(unittest.TestCase):
    @unittest.skipUnless((LONG/'sid-151.ts').is_file(), 'private SID 151 archive absent')
    def test_demo_matches_real_capture_and_playback(self):
        pair = compare(LONG/'sid-151.ts', LONG/'sid-151.b25.ts', playback_log=LONG/'playback.json')
        archive = demo()
        self.assertEqual(pair, {k:archive[k] for k in pair})
        self.assertEqual(pair['before']['carousel']['completed'], 0)
        self.assertEqual(pair['after']['carousel']['completed'], 24)
        timing = json.loads((LONG/'playback.json').read_text(encoding='utf-8'))
        log = timing['telemetry'][0]
        self.assertEqual((timing['mpv_exit'], log['file']), (0, 'sid-151.b25.ts'))
        tail = json.loads((LONG/'decode-tail.json').read_text(encoding='utf-8'))
        self.assertEqual(archive['decode_warnings'], bool(tail['errors']))
        self.assertEqual(archive['playback'], dict(width=log['video-params/w'],
                         height=log['video-params/h'], decoder_drops=log['decoder-frame-drop-count'],
                         peak_abs_avsync_ms=log['peak_abs_avsync_s']*1000))
        audit = json.loads((LONG/'b25.json').read_text(encoding='utf-8'))
        self.assertEqual(pair['before']['pcr_duration_s'], audit['pcr_duration_s'])
        for key, name in (('before', 'input'), ('after', 'output')):
            self.assertEqual(pair[key]['encrypted'], audit[name]['scrambled'])
            self.assertEqual(pair[key]['packets'], audit[name]['packets'])

    @unittest.skipUnless((SHORT/'ts-4010.ts').is_file(), 'private full-TS archive absent')
    def test_three_full_multiplexes(self):
        for i, encrypted in enumerate((15804, 14436, 11704)):
            pair = compare(SHORT/f'ts-401{i}.ts', SHORT/f'ts-401{i}.b25.ts', 151+10*i)
            src = pair['before']
            self.assertEqual((pair['status'], src['tsid']), ('clear_flags', 0x4010+i))
            self.assertEqual((src['packets'], src['cc'], src['tei']), (17536, 0, 0))
            self.assertEqual((src['encrypted'], pair['after']['encrypted']), (encrypted, 0))
            self.assertLess(src['av_encrypted'], encrypted)
            self.assertAlmostEqual(src['bitrate_mbps'], 17.39, places=3)


if __name__ == '__main__':
    unittest.main()
