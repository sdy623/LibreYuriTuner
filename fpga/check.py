"""Check the Monitor-02 file list, ROM closure and optionally the generated radio."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

fpga=Path(__file__).resolve().parent
rtl=fpga/"top-s"

def logic(p):
    return re.sub(rb'\(\* src = "[^"]+" \*\)', b'', p.read_bytes()).splitlines()

def verify():
    names=(rtl/"sources.f").read_text().splitlines()
    if len(names)!=7 or set(names)!={p.name for p in rtl.glob("*.*v")}:
        raise ValueError("Unexpected RTL inventory")
    used=set()
    for name in names:
        used.update(re.findall(r'\$readmem[bh]\("([^"]+)"',(rtl/name).read_text(encoding="utf8")))
    if len(used)!=90 or used!={p.name for p in rtl.glob("*.mem")}:
        raise ValueError("ROM set does not match the RTL")
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([sys.executable,"-B",str(fpga/"tests/make_roms.py"),folder],check=True)
        for name in sorted(used):
            if name.startswith("b2cfo_") and (Path(folder)/name).read_bytes()!=(rtl/name).read_bytes():
                raise ValueError(name)
    print("7 HDL inputs, 90 referenced memories, four regenerated CFO ROMs OK")
    if len(sys.argv)==2:
        gen=Path(sys.argv[1])
        for name in sorted(used):
            if name.startswith("radio-") and (gen/name).read_bytes()!=(rtl/name).read_bytes():
                raise ValueError(name)
        from monitor import lift
        with tempfile.TemporaryDirectory() as tmp:
            candidate=Path(tmp)/"radio.v"
            candidate.write_bytes((gen/"radio.v").read_bytes())
            lift(candidate)
            rebuilt=logic(candidate)
        if rebuilt!=logic(rtl/"radio.v"):
            raise ValueError("radio logic mismatch; use the documented versions and PYTHONHASHSEED=0")
        print("86 regenerated radio memories and RTL match (source location attributes excluded)")

if __name__=="__main__":
    verify()
