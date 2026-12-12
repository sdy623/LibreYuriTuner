"""ReceiverLab lifecycle tests. The only radio here is a test double."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from yurituner import training, lab
from yurituner.studio import ReceiverLab

IF = training.IF_HZ


class StudioTest(unittest.TestCase):
    def setUp(self):
        output = patch("yurituner.studio._Output")
        self.draw = output.start().return_value
        self.addCleanup(output.stop)

    def test_local_discovery_switch_export_and_no_stale_selection(self):
        with patch("yurituner.studio.Tuner") as tuner, patch("yurituner.lab.Tuner") as capture:
            desk = ReceiverLab()
            self.assertIn("Demo News", desk.discover(IF)._repr_html_())
            with tempfile.TemporaryDirectory() as tmp:
                paths = []
                for i, (tsid, sid, video) in enumerate([(0x4010,151,256),(0x4010,152,258),(0x4012,171,256)]):
                    desk.select(i)
                    p = Path(tmp)/f"{i}.ts"
                    r = desk.receive(packets=8193, save_as=p)["ts"]
                    self.assertEqual((r["tsid"],r["sid"],r["cc"],r["tei"]), (tsid,sid,0,0))
                    self.assertIn(video, [k["pid"] for k in r["pids"] if k["role"]=="video"])
                    self.assertEqual(p.stat().st_size,8193*188)
                    paths.append(p.read_bytes())
                self.assertEqual(paths[0],paths[1])
                self.assertNotEqual(paths[0],paths[2])
                with self.assertRaises(FileExistsError):
                    desk.receive(save_as=p)
                self.assertEqual(paths[2],p.read_bytes())
            self.assertIn("No lock", desk.discover(IF+10)._repr_html_())
            with self.assertRaises(ValueError):
                desk.receive()
            tuner.assert_not_called()
            capture.assert_not_called()

    def test_unconfirmed_busy_and_backend_mismatch(self):
        with patch("yurituner.studio.Tuner") as factory:
            for confirm in (False, "False", 1, None):
                with self.assertRaises(ValueError):
                    ReceiverLab("b2",confirm_rf=confirm)
            factory.assert_not_called()
            tv = factory.return_value.__enter__.return_value
            for backend, state in [("mock","playing"),("b2","idle")]:
                tv.status.return_value = dict(backend=backend,state=state)
                with self.assertRaises(RuntimeError):
                    ReceiverLab("mock").discover(IF)
            tv.stop.assert_not_called()
            tv.scan.assert_not_called()
            tv.tune.assert_not_called()

    def test_monitor_reads_only_and_handles_stale_or_idle(self):
        with patch("yurituner.studio.Tuner") as factory:
            tv = factory.return_value.__enter__.return_value
            tv.channels.return_value = [dict(name="<Station>",if_hz=IF, tsid=0x4010, sid=151, onid=4)]
            s = dict(state="playing", backend="b2", requested_if_hz=IF, session=9,
                     tsid=0x4010, sid=151, locked=True, transport={"packets":19},
                     fpga=dict(valid=True,age_ms=1500,run={"head":9876}),stream={"payload_bytes_sent":188})
            tv.status.return_value = s
            desk = ReceiverLab("monitor")
            desk.monitor(0)
            view = self.draw.call_args.args[0]._repr_html_()
            self.assertIn("&lt;Station&gt;",view)
            self.assertIn("STALE",view)
            self.assertNotIn("9,876",view)
            tv.status.return_value = dict(s,state="idle")
            desk.monitor(0)
            self.assertNotIn("Station",self.draw.call_args.args[0]._repr_html_())
            with self.assertRaises(ValueError):
                desk.discover(IF)
            with self.assertRaises(ValueError):
                desk.receive()
            self.assertEqual([c[0] for c in tv.method_calls],["status","channels","status"])

    def test_timed_receive_updates_and_stops_at_a_complete_batch(self):
        with patch("yurituner.lab.Tuner") as factory, patch("yurituner.lab.monotonic") as clock:
            tv = factory.return_value.__enter__.return_value
            clock.side_effect = [0,0,0,0,0.4,0.6,0.6,0.6,1.01,1.01]
            tv.status.side_effect = [dict(state="idle",backend="mock"),{},{},{},dict(state="idle",drained=True)]
            blocks = training.batches(training.discover(IF)["channels"][0],4096)
            tv.read_packets.side_effect = blocks
            progress = Mock()
            r = lab.receive(if_hz=IF,tsid=0x4010,sid=151,seconds=1,on_snapshot=progress)
            self.assertEqual([c.args[1]["packets"] for c in progress.call_args_list],[2048,4096])
            self.assertEqual(r["ts"]["packets"],4096)
            self.assertEqual(r["elapsed_s"],1.01)
            tv.stop.assert_called_once()

    def test_select_invalid_row_clears_previous_service(self):
        desk=ReceiverLab()
        desk.discover(IF)
        desk.select(0)
        with self.assertRaises(ValueError):
            desk.select(-1)
        with self.assertRaises(ValueError):
            desk.receive()


if __name__ == "__main__":
    unittest.main()
