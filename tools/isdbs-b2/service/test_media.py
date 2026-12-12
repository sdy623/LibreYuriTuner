"""No RF, internet, card or viewer required. Run beside test_studio.py."""
from pathlib import Path
import tempfile
import time
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import shutil

from yurituner.media import MediaBridge, _encoder
from yurituner.studio import ReceiverLab
from yurituner.training import discover, batches

IF = 1049480000


class BridgeTests(TestCase):
    def test_live_uses_selected_row_and_explicit_consent(self):
        with patch.object(MediaBridge,"live") as start:
            for mode in ("offline","monitor"):
                with self.assertRaises(ValueError):
                    ReceiverLab(mode).watch(confirm_rf=True)
            d = ReceiverLab("b2", confirm_rf=True, port=32450)
            d.channels = [dict(sid=171,tsid=0x4012,if_hz=IF)]
            d._pick = 0
            with self.assertRaises(ValueError):
                d.watch()
            start.assert_not_called()
            d.watch(confirm_rf=True)
            start.assert_called_once_with(if_hz=IF,tsid=0x4012,port=32450,backend="b2",confirm_rf=True)

    def test_hardware_never_implicit(self):
        b = MediaBridge()
        with patch("yurituner.media.Tuner") as factory:
            for permission in [None, False, 1, "True"]:
                with self.assertRaises(ValueError):
                    b.live(if_hz=IF, tsid=0x4010, confirm_rf=permission)
            factory.assert_not_called()
        self.assertIsNone(b.url)

    def test_source_and_encoder(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"partial.ts"
            p.write_bytes(b"x"*189)
            with self.assertRaisesRegex(ValueError, "188-byte"):
                MediaBridge().replay(p)
        args = _encoder("ffmpeg", 171)
        self.assertIn("0:p:171:a:0", args)
        self.assertIn("0:p:171:v:0", args)

    def setUp(self):
        if not shutil.which("ffmpeg") and self._testMethodName.startswith("test_service"):
            self.skipTest("FFmpeg required")
        self.b = MediaBridge()
        self.addCleanup(self.b.close)

    def test_service_busy(self):
        with patch("yurituner.media.Tuner") as api:
            control = api.return_value.__enter__.return_value
            control.status.return_value = {"backend":"mock", "state":"playing"}
            self.b.live(if_hz=IF, tsid=0x4010, backend="mock")
            self.assertTrue(self.b._done.wait(4))
            self.assertIn("busy", self.b.status()["error"])
            control.tune.assert_not_called()
            control.stop.assert_not_called()
            control.read_packets.assert_not_called()

    def test_service_monitor_ownership_and_cleanup(self):
        with patch("yurituner.media.Tuner") as api:
            control = api.return_value.__enter__.return_value
            control.session = 7
            running = dict(state="playing",backend="mock",session=7,locked=True,
                           fpga=dict(valid=True,age_ms=1,run=dict(head=512)))
            control.status.side_effect = lambda: (dict(backend="mock",state="idle",drained=True)
                                                  if not control.tune.called or control.stop.called else running)
            ch = discover(IF)["channels"][0]
            data = next(batches(ch,512))
            def read(count):
                time.sleep(.04)
                return data
            control.read_packets.side_effect = read
            self.b.live(if_hz=IF, tsid=0x4010, backend="mock")
            url = self.b.url
            root = self.b._root
            time.sleep(.25)
            self.assertEqual(self.b.status()["receiver"], running)
            self.assertGreater(self.b.status()["before"]["packets"],0)
            with urlopen(url+"status.json",timeout=2) as r:
                self.assertEqual(r.headers["Cache-Control"],"no-store")
                self.assertNotIn("Access-Control-Allow-Origin",r.headers)
            for bad in [url+"../local_ca.py",url+"part0.ts.tmp",url.split("/"+self.b._prefix[1:])[0]+"/",
                        Request(url,headers={"Host":"not-local.invalid"})]:
                with self.assertRaises(HTTPError) as e:
                    urlopen(bad,timeout=2)
                self.assertEqual(e.exception.code,404)
            self.b.close()
            control.tune.assert_called_once_with(IF,0x4010,151)
            control.stop.assert_called_once()
            self.assertTrue(self.b.status()["drained"])
            self.assertFalse(root.exists())
            self.assertIsNone(self.b.url)
