"""Check every byte after exactly one superframe of acquisition on the sample profile."""
from pathlib import Path
import json
import struct
import sys

def compare(vectors, run):
    stats=json.loads((run/"results.json").read_text(encoding="utf8"))
    snap=stats["snapshot"]
    rows=list(struct.iter_unpack("<II188s",(run/"records.bin").read_bytes()))
    if len(rows)!=1920 or stats["packets"]!=len(rows) or snap["head"]!=snap["tail"] or snap["head"]!=len(rows):
        raise ValueError("Expected a drained ring and 1,920 packets")
    for k in ("tmcc_errors","rs_bad","dropped","malformed","ts_drops","ts_errors","rx_overruns"):
        if snap[k]:
            raise ValueError(k)
    if any(seq!=i for i,(seq,_,_) in enumerate(rows)):
        raise ValueError("TSR2 sequence gap")
    for tid in (0x4010,0x4011,0x4012):
        ref=(vectors/f"expected-{tid:04x}.ts").read_bytes()
        data=b"".join(p for _,tag,p in rows if tag&65535==tid)
        if len(ref)!=768*188 or data!=ref[128*188:]:
            raise ValueError(f"Mismatch on TS_ID {tid:#x}")
        print(f"{tid:#x}: 640/640 exact; 128-packet startup prefix excluded")
    print("ADC losses / restarts / errors:",snap["adc_losses"],snap["adc_restarts"],snap["errors"])

if __name__=="__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
