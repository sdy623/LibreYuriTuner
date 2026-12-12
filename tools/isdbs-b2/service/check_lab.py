"""Execute the staged notebooks in fresh kernels. Optional WSL replay only."""
import argparse
import csv
import os
from pathlib import Path
import re
import subprocess
from contextlib import contextmanager
from zipfile import ZipFile

import nbformat
from nbclient import NotebookClient
from nbconvert import HTMLExporter


@contextmanager
def mock_port(arm, stations=None):
    from windows_e2e import HOST, HERE
    exe = arm.resolve(strict=True).relative_to(HERE.parents[2]).as_posix()
    args = [] if stations is None else [stations.resolve(strict=True).relative_to(HERE.parents[2]).as_posix()]
    host = subprocess.Popen(["wsl.exe","-d","Ubuntu-22.04","--exec","python3","-B","-c",HOST,exe,*args],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=HERE)
    try:
        ready = host.stdout.readline().decode().split()
        assert len(ready) == 2 and ready[0] == "READY", ready
        yield int(ready[1])
    finally:
        host.stdin.close()
        assert host.wait(timeout=18) == 0


def run(folder, lang, out, port=None, *, english_kit=False):
    notebook = nbformat.read(folder/f"ReceiverLab-{lang}.ipynb", as_version=4)
    nbformat.validate(notebook)
    for cell in notebook.cells:
        if cell.cell_type == "code":
            assert len(cell.source.splitlines()) <= 10
            if port:
                cell.source = cell.source.replace('MODE = "offline"', 'MODE = "mock"')
                cell.source = cell.source.replace("PORT = 21520", "PORT = "+str(port))
    checks = """assert view.peak_offset_hz == 5e6 and mirror.analyze().peak_offset_hz == -5e6
assert clean['packets'] == 2048 and clean['cc'] == 0 and fault['cc'] == 1
assert history['before']['av_encrypted'] == 289684 and history['after']['av_encrypted'] == 0
assert abs(aim.azimuth_deg - 224.46)<.01 and abs(aim.elevation_deg-38.02)<.01
assert abs(voltage - 58.75) < .01 and abs(field - 100.75) < .01
"""
    checks += ("""assert capture['ts']['packets'] == 8192 and capture['ts']['cc'] == 0
assert capture['stopped']['drained'] and probe.report()['packets']==8193
""" if port else "assert MODE=='offline' and capture is None")
    studio = any(c.id.startswith("studio-") for c in notebook.cells)
    if studio:
        checks += """
assert result["ts"]["packets"] == 8192 and result["ts"]["cc"] == result["ts"]["tei"] == 0
assert result["ts"]["tsid"] == desk.selected["tsid"] == 0x4010
assert result["ts"]["sid"] == desk.selected["sid"] == 151
assert result["ts"]["av_packets"] > 0 and result["ts"]["pcr_duration_s"] > 0
if MODE == "offline":
    assert len(desk.channels)==3 and result["live"] is result["stopped"] is None
else:
    assert {c["tsid"] for c in desk.channels} == {0x4010,0x4011,0x4012}
    assert capture["live"]["locked"] and capture["live"]["fpga"]["run"]["head"] > 0
print("STUDIO", MODE, len(desk.channels), desk.selected["name"], result["ts"]["packets"])
"""
    if english_kit and lang == "en":
        table = Path(__file__).resolve().parents[3]/"analysis/isdbs-oracle/output/tc8psk-branches.csv"
        with table.open(encoding="utf-8") as fp:
            vectors = [(int(r["state"]), int(r["next_state"]), 2*int(r["c0"])+int(r["c1"]),
                        int(r["b1"]), int(r["b0"]), round(1024*float(r["i"])), round(1024*float(r["q"])))
                       for r in csv.DictReader(fp)]
        assert len({(p,b1,b0) for p,_,_,b1,b0,_,_ in vectors}) == len(vectors) == 256
        checks += f"""
from pathlib import Path
assert Path(pl.__file__).resolve() == (Path.cwd()/"yurituner/pl.py").resolve()
assert IF_HZ == 1049480000 and SOURCE == "dish" and CONFIRM_RF is False
assert survey.signed_bin == 482 and silent.step_q32 == 0
assert kept == [0,3,6] and corrected == 2 and sequence == 42
for p, ns, xy, high, low, i, q in {vectors!r}:
    assert trace_pair(ns, history_row(i,q,(p & 1) << ns)) == (p,xy,high,low)
"""
    notebook.cells.append(nbformat.v4.new_code_cell(checks))
    NotebookClient(notebook, timeout=65, kernel_name="python3").execute(cwd=str(folder.resolve()))
    notebook.cells.pop()
    label = f"ReceiverLab-{lang}" + ("-mock" if port else "")
    panels = [o.data["text/html"] for c in notebook.cells if c.cell_type=="code"
              for o in c.outputs if "text/html" in o.get("data", {})]
    assert len(panels) >= (7 if port else 4), len(panels)
    if studio:
        if any(c.id.startswith("guide-") for c in notebook.cells):
            ref = next(x for x in panels if "2026-12-12-bs" in x)
            assert all(key in ref for key in ("BS-TBS","0x4011","1049.480","QVC","0x7160","2013.000"))
        table = next(x for x in panels if "ONID" in x and "<table" in x and "2026-12-12-bs" not in x)
        if "02 / CARRIER MAP" in table:
            assert "PMT PID" in table and "JST" in table
            if not port:
                assert "Demo News / Lesson" in table and "Demo News / Review" in table
            assert any("ARIB STD-B24" in x for x in panels)
        summary = next(x for x in panels if "PMT  " in x and "PCR  " in x)
        assert "0x4010" in table and "0x4012" in table and "151" in summary
        if port and (folder/"StationGuide/public/stations.tsv").is_file():
            assert all(name in table for name in ("BS朝日", "BS-TBS", "BSテレ東"))
            assert "QVC" not in table
        assert ("DDR" in summary if port else "Demo News" in summary)
        print(label,"channel table and live summary PASS", flush=True)
    nbformat.write(notebook, out/(label+".ipynb"))
    html, _ = HTMLExporter(template_name="lab", embed_images=True).from_notebook_node(
        notebook, resources={"metadata": {"path": str(folder.resolve())}})
    if studio:
        assert 'src="data:image/png;base64,' in html
        html = re.sub(r'(?is)<script\b.*?</script>|<link\b[^>]*>', '', html)
        html = html.replace("<head>", """<head><meta http-equiv="Content-Security-Policy"
          content="default-src 'none'; style-src 'unsafe-inline'; img-src data:;">
          <title>LibreYuriTuner | ISDB-S ReceiverLab</title>""")
        html = html.replace("</head>", """<style>
          body.jp-Notebook {max-width:1180px;margin:auto}
          .jp-RenderedHTMLCommon img {max-width:100%;height:auto}
          pre {white-space:pre-wrap!important;overflow-wrap:anywhere}
          </style></head>""")
        if english_kit and lang == "en":
            print("TC8PSK: 256 independent branches PASS; diagram embedded")
    (out/(label+".html")).write_text(html, encoding="utf-8")
    print(label, "PASS", len(notebook.cells), "cells,",len(panels),"HTML panels",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--mock-arm", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--english", action="store_true", help="Check the standalone English ZIP")
    mode.add_argument("--bilingual", action="store_true", help="Check both notebooks in a lab ZIP")
    args = parser.parse_args()
    if not __debug__:
        parser.error("keep assertions enabled")
    args.out.mkdir(parents=True, exist_ok=False)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ.pop("PYTHONPATH", None)
    os.environ.pop("YURITUNER_MOCK_PORT", None)
    if args.english or args.bilingual:
        from package_lab import collect
        files = collect(english=args.english)
        lab = args.out/"ReceiverLab"
        with ZipFile(args.kit) as archive:
            assert sorted(archive.namelist()) == sorted("ReceiverLab/"+name for name in files)
            for name, path in files.items():
                data = archive.read("ReceiverLab/"+name)
                assert data == path.read_bytes(), name
                dest = lab/name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
        languages = ("zh","en") if args.bilingual else ("en",)
        for lang in languages:
            run(lab, lang, args.out, english_kit=True)
        if args.mock_arm:
            with mock_port(args.mock_arm, lab/"StationGuide/public/stations.tsv") as port:
                for lang in languages:
                    run(lab, lang, args.out, port, english_kit=True)
        raise SystemExit(0)
    ps = args.kit/"ps/ReceiverLab"
    win = args.kit/"windows"
    for path in ps.rglob("*"):
        if path.is_file():
            assert path.read_bytes() == (win/path.relative_to(ps)).read_bytes(), path
    run(ps,"zh",args.out)
    run(win,"en",args.out)
    if args.mock_arm:
        with mock_port(args.mock_arm) as port:
            run(win,"zh",args.out,port)
