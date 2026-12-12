"""ReceiverLab's bundled data goes through the same PSI and TS analyzers."""
import unittest
from unittest.mock import patch

from yurituner import training
from yurituner.transport import Transport, psi


class TrainingTests(unittest.TestCase):
    def setUp(self):
        self.result = training.discover(training.IF_HZ)
        self.channels = self.result['channels']

    def test_discovery_reports_actual_tables(self):
        self.assertEqual(
            [(c['tsid'], c['sid'], c['name']) for c in self.channels],
            [(0x4010, 151, 'Demo News'), (0x4010, 152, 'Demo Culture'), (0x4012, 171, 'Demo Sports')],
        )
        attempt, = self.result['attempts']
        self.assertEqual((attempt["if_hz"],attempt["locked"],attempt["services"],attempt["read_packets"]),
                         (training.IF_HZ,True,3,256))
        self.assertEqual(len(attempt["eit_pf"]),6)
        with patch.object(psi.Tables, 'feed'):
            self.assertEqual(training.discover(training.IF_HZ)['channels'], [])

    def test_switch_service_without_changing_transport(self):
        first, second, third = self.channels
        streams = [b''.join(training.batches(c, 256)) for c in self.channels]
        self.assertEqual(streams[0], streams[1])
        self.assertNotEqual(streams[0], streams[2])
        for channel, data, video, sids in zip(self.channels, streams, (0x100, 0x102, 0x100),
                                              ([151, 152], [151, 152], [171])):
            report = Transport(channel['sid']).feed(data).report()
            self.assertEqual(report['tsid'], channel['tsid'])
            self.assertEqual(report['programs'], sids)
            pids = {r['role']: r['pid'] for r in report['pids']}
            self.assertEqual((pids['video'], pids['audio']), (video, video+1))
            self.assertGreater(report['pcr_duration_s'], 0)

    def test_packet_budget_cc_and_tail(self):
        for size in (8192, 8193):
            blocks = list(training.batches(self.channels[0], size))
            self.assertEqual([len(block)//188 for block in blocks],
                             [2048]*4 + ([1] if size == 8193 else []))
            reader = Transport()
            for block in blocks:
                reader.feed(block)
            report = reader.report()
            self.assertEqual(report['packets'], size)
            self.assertEqual((report['cc'], report['tei'], report['duplicates']), (0, 0, 0))
            self.assertAlmostEqual(report['pcr_duration_s'], 1.008)
            self.assertEqual(report['psi_errors'], {})

    def test_unknown_if_and_invalid_tune(self):
        unknown = training.IF_HZ + 1
        result = training.discover(unknown)
        self.assertEqual(result['channels'], [])
        self.assertEqual(result['attempts'], [dict(if_hz=unknown, locked=False, services=0,
                                                   read_packets=0, other_services=[], eit_pf=[])])
        with self.assertRaisesRegex(ValueError, 'in Hz'):
            training.discover(1049)
        with self.assertRaises(ValueError):
            next(training.batches(dict(self.channels[0], sid=171), 1))


if __name__ == '__main__':
    unittest.main()
