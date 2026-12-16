"""Check the committed RTL manifests and ROM inputs without invoking a simulator."""
import re
from pathlib import Path

here = Path(__file__).resolve().parent
rom = re.compile(r'\$readmem[bh]\s*\(\s*"([A-Za-z0-9_.-]+)"')

for name in ("static", "s", "t", "loop"):
    part = here / name
    names = (part / "sources.f").read_text(encoding="ascii").split()
    if (not names or len(names) != len(set(names)) or
            any(not re.fullmatch(r'[A-Za-z0-9_.-]+\.(?:sv|v)', n) for n in names)):
        raise SystemExit(f"{name}: invalid manifest")
    found = set()
    for filename in names:
        found.update(rom.findall((part / filename).read_text(encoding="utf-8")))
    for filename in found:
        path = part / filename
        if not path.is_file() or not path.stat().st_size:
            raise SystemExit(f"{name}: ROM missing or empty: {filename}")
    print(f"{name}: {len(names):2} RTL files, {len(found):2} ROM references")

slots = (here / "static/st02_slots.mem").read_text().split()
if not (len(slots) == 1152 and slots.count("0") == 488 and
        slots.count("1") == 16 and slots.count("2") == 648):
    raise SystemExit("T slot ROM counts do not match one quarter of the supported frame")
print("PASS ST-02 source manifests and slot ROM")
