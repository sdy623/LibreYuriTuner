"""End-to-end demo using the public API, generated PSI and a local daemon."""
from pathlib import Path
import subprocess
import sys
from yurituner import Tuner, training, broadcast, transport

here=Path(__file__).resolve().parent
if len(sys.argv)!=2 or not __debug__:
    raise SystemExit("python3 -B check_demo.py /path/to/yuritunerd")
stations=here.parent.parent.parent/"LibreYuriTuner/station-guide/public/stations.tsv"
station_args=["--stations",str(stations)] if stations.is_file() else []
with subprocess.Popen([str(Path(sys.argv[1]).resolve(strict=True)), "--fast-switch", "--mock", str(here/"board/demo_worker.py"),
                       *station_args,
                       "--port","0"], stdout=subprocess.PIPE, text=True) as child:
    try:
        ready,port=child.stdout.readline().split()
        assert ready=="READY"
        with Tuner(int(port)) as tv:
            assert tv.status()["backend"]=="mock"
            result=tv.scan([training.IF_HZ])
            rows=result["channels"]
            assert [c["sid"] for c in rows]==[151,152,171]
            assert all(c["onid"]==0x7ffe for c in rows)
            events=broadcast.PresentFollowing(rows)
            for raw in result["attempts"][0]["eit_pf"]:
                events.section(bytes.fromhex(raw))
            with Tuner(int(port)) as observer:
                for i,row in enumerate(rows):
                    tv.tune(row["if_hz"],row["tsid"],row["sid"])
                    tv.read_packets(256)
                    state=observer.request("OBSERVE")
                    assert state["sid"]==row["sid"] and state["symbols"] is None
                    if not i:
                        epoch=state["fpga"]["epoch"]
                    else:
                        assert state["fpga"]["epoch"]==epoch
                        assert state["switch"]["path"]==("sid" if row["tsid"]==rows[i-1]["tsid"] else "tsid")
                tv.stop()
                assert observer.status()["drained"]
            for row in rows:
                assert all(events.pair(row))
                tv.select(row["sid"])
                data=tv.read_packets(8192)
                tv.stop()
                assert tv.status()["drained"]
                report=transport.Transport(row["sid"]).feed(data).report()
                assert report["cc"]==report["tei"]==0 and report["tsid"]==row["tsid"]
                print("PASS",row["sid"], report["packets"], "packets, EIT, stop and drain")
    finally:
        child.terminate()
        child.wait(timeout=15)
