"""Build local, deterministic tri-mux TS input; the Rust shaper never accesses RF."""
from pathlib import Path
import json
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"tools/isdbs-b2/service"))
from yurituner import training

if __name__=="__main__":
    if len(sys.argv)!=3:
        raise SystemExit("vector.py /path/to/bs1_sample NEW_OUTPUT")
    exe=Path(sys.argv[1]).resolve(strict=True)
    out=Path(sys.argv[2])
    out.mkdir()
    for i in range(3):
        tid=0x4010+i
        sid=151+10*i
        training._MUX[tid]=((sid, f"LAB {i+1}"),)
        data=b"".join(training.batches(dict(tsid=tid,sid=sid,if_hz=training.IF_HZ),768))
        (out/f"media-{tid:04x}.ts").write_bytes(data)
    subprocess.run([str(exe)],cwd=out,check=True)
    meta={"global":{"core:version":"1.0.0","core:sample_rate":40000000,"core:datatype":"ci16_le",
                    "core:description":"Generated baseband; no RF. TC8PSK 3x16 slots; +5800 Hz; dummy PES."},
          "captures":[{"core:sample_start":0,"core:frequency":0}],"annotations":[]}
    (out/"input.sigmf-meta").write_text(json.dumps(meta,indent=2),encoding="utf8")
