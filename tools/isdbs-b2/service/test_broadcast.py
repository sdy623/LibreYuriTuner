"""Synthetic caption and EIT regressions; no receiver or recordings."""
import shutil
import unittest

from yurituner import captions, broadcast, training
from yurituner.studio import ReceiverLab
from yurituner.transport import psi

class GuideTests(unittest.TestCase):
    def test_current_and_following(self):
        row = training.discover(training.IF_HZ)["channels"][0]
        reader=broadcast.PresentFollowing([row])
        section=next(training._events(row["tsid"]))
        reader.section(section[:-1]+bytes([section[-1]^1]))
        self.assertEqual(reader.pair(row),(None,None))
        for batch in training.batches(row,256,31):
            reader.feed(batch)
        now,following=reader.pair(row)
        self.assertIn("Lesson",now["title"])
        self.assertIn("Review",following["title"])
        self.assertEqual(reader.pair(dict(row,onid=4)),(None,None))
        self.assertEqual(reader.pair(dict(row,tsid=0x4011)),(None,None))

    def test_actual_and_other_have_independent_versions(self):
        row = training.discover(training.IF_HZ)["channels"][0]
        reader = broadcast.PresentFollowing([row])
        present,following = list(training._events(row["tsid"]))[:2]
        reader.section(present)
        body=bytearray(following[8:-4])
        body[5]=0x4f
        reader.section(psi.section(0x4f,row["sid"],9,bytes(body),1,1))
        self.assertTrue(all(reader.pair(row)))
        reader.section(psi.section(0x4e,row["sid"],1,present[8:14],0,1))
        self.assertIsNone(reader.pair(row)[0])

    def test_clear(self):
        desk=ReceiverLab()
        markup=desk.discover(training.IF_HZ)._repr_html_()
        for item in ["CARRIER MAP","PMT PID","0x1000","Lesson","Review"]:
            self.assertIn(item,markup)
        desk.discover(training.IF_HZ+1)
        self.assertFalse(desk.channels or desk.auxiliary or desk.pf.events)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_caption(self):
        result=captions.demo()
        if result["state"]=="unsupported":
            self.skipTest("FFmpeg lacks libaribcaption")
        self.assertEqual(result["state"],"decoded")
        self.assertEqual(result["pid"],0x130)
        self.assertEqual(result["lines"],[("00:00:00,500","テスト字幕")])
