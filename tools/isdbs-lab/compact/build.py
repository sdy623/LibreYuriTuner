"""Generate the legacy compact syncer or the pilot-aided radio (--trial stable)."""
import argparse, json, os, subprocess, sys
from pathlib import Path
from amaranth import Signal
from amaranth.back import rtlil
root=Path(__file__).resolve().parents[3]
# Local synchronizer, carrier, frontend and metric share the parent lab interfaces.
sys.path.append(str(root/"tools/isdbs-lab"))
from weak_acquire import WeakAcquire

p=argparse.ArgumentParser()
p.add_argument("--synth",action="store_true")
p.add_argument("--radio",action="store_true")
p.add_argument("--lockfix",action="store_true",help="isolate outputs from the archived compact OOC baseline")
p.add_argument("--trial",choices=["ablation","stable"])
a=p.parse_args()
dest=root/"analysis"/("isdbs-lockfix" if a.lockfix else "isdbs-compact")
if a.trial:
    dest=root/"analysis/isdbs-next"/a.trial
if a.radio:
    dest=dest/"radio"
    from air import Air
    from radio import Radio
    from weak_tracking import WeakTracking
    opts = dict(syncer=WeakAcquire, qualified=True, carrier=WeakTracking)
    if a.trial:
        from functools import partial
        from iqtap import IQTop
        from fast_front import SymbolFrontend
        from fast_metric import PipelineMetric
        from carrier import PilotTracking
        from align import AlignedAcquire
        opts.update(front_factory=partial(IQTop, frontend=SymbolFrontend),
                    carrier=PilotTracking, syncer=AlignedAcquire,
                    metric_factory=partial(PipelineMetric, marginal=a.trial=="stable"))
    dut=Radio(Air(json.loads((root/"analysis/isdbs-iqtap/nominal.json").read_text()),
                  **opts), output_stage=bool(a.trial))
    name="radio"
else:
    dut=WeakAcquire()
    name="weak_acquire"
dest.mkdir(exist_ok=False,parents=True)
os.environ["YOWASP_CACHE_DIR"]=str(dest/"cache")
yosys=Path(sys.executable).with_name("yowasp-yosys.exe" if os.name=="nt" else "yowasp-yosys")
ports={k:(s,None) for k,s in vars(dut).items() if isinstance(s,Signal)}
(dest/f"{name}.il").write_text(rtlil.convert(dut,name=name,ports=ports),newline="\n")
def run(cmd,log):
    with (dest/log).open("wb") as f:
        subprocess.run([yosys,"-p",cmd],cwd=dest,stdout=f,stderr=subprocess.STDOUT,check=True)
run(f"read_rtlil {name}.il; proc; opt; memory_collect; write_verilog -extmem {name}.v; "
    f"design -reset; read_verilog {name}.v; hierarchy -check -top {name}; proc; check -assert",
    f"{name}-export.log")
if a.synth:
    run(f"read_rtlil {name}.il; synth_xilinx -family xc7 -flatten -top {name} -noiopad -noclkbuf; "
        f"tee -o {name}-stat.txt stat; tee -o {name}-check.txt check -assert",f"{name}-synth.log")
    print((dest/f"{name}-stat.txt").read_text())
