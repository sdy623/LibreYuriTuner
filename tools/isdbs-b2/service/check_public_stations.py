"""Exercise the public TSV directly via the unmodified ARM Receiver Service, mock mode only."""
from pathlib import Path
import json
import sys
from check_lab import mock_port
from yurituner import Tuner
from yurituner.transport import Transport

if not __debug__ or len(sys.argv)!=3:
    raise SystemExit("Pass path/to/ARM/yuritunerd and an extracted StationGuide/public directory")
table=Path(sys.argv[2])/"stations.tsv"
with mock_port(Path(sys.argv[1]),table) as port, Tuner(port) as t:
    assert t.status()["backend"]=="mock"
    result = t.scan([1049480000])
    scanned = result["channels"]
    attempt, = result["attempts"]
    if "other_services" in attempt:
        from yurituner.broadcast import PresentFollowing
        aux, = attempt["other_services"]
        assert (aux["sid"],aux["tsid"],aux["pmt_pid"],aux["kind"])==(768,0x4011,0x195f,"data")
        pf=PresentFollowing(scanned)
        for item in attempt["eit_pf"]:
            pf.section(bytes.fromhex(item))
        slots={c["sid"]:tuple(map(bool,pf.pair(c))) for c in scanned}
        assert slots[151]==slots[171]==(True,True) and slots[161]==(False,True), slots
        print("Verified scan PMTs, data SID 768 and EIT slots", slots)
    assert len(scanned)==9 and t.channels()==scanned
    expected={151:("BS朝日",0x4010),161:("BS-TBS",0x4011),171:("BSテレ東",0x4012)}
    for sid,(name,tsid) in expected.items():
        mux=[c for c in scanned if c["tsid"]==tsid]
        assert {c["sid"] for c in mux}=={sid,sid+1,sid+2}
        assert all(c["name"]==name and c["onid"]==4 for c in mux),mux
        selection=t.select(sid,tsid=tsid,onid=4)
        assert selection["name"]==name
        ts=Transport(sid).feed(t.read_packets(8192)).report()
        t.stop()
        assert ts["tsid"]==tsid and ts["av_packets"]>0 and ts["cc"]==ts["tei"]==0
        assert t.status()["drained"]
        print(name,hex(tsid),sid,"8192 packets, CC=TEI=0, drained")
    print(json.dumps(scanned,ensure_ascii=False))
