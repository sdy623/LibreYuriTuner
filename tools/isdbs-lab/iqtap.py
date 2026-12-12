"""Raw, full-resolution zk port of the fixed-version SymbolsRx core.

Coefficients and registers are compiled from the Rust-designed params.json.
Reset restarts the core; ready is asserted after the START edge. Supply input
only while ready. No packer, GPIO controller or off-chip data is required.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / "analysis/isdbs-iqtap"
sys.path.insert(0, str(ROOT / "fpga/reference"))
from amaranth import Elaboratable, Module, Signal, signed
from amaranth.back import rtlil
from isdb_fpga.frontend import SymbolFrontend


class IQTop(Elaboratable):
    def __init__(self, document=None, *, frontend=SymbolFrontend):
        self.frontend = frontend
        self.document = document or json.loads((LAB / "params.json").read_text())
        self.iv, self.i, self.q = Signal(), Signal(signed(16)), Signal(signed(16))
        self.ov, self.oi, self.oq = Signal(), Signal(signed(16)), Signal(signed(16))
        self.ready = Signal()

    def elaborate(self, platform):
        m = Module()
        p = self.document["params"]
        m.submodules.core = core = self.frontend(p["taps"], self.document["cos_table"],
                                                  p["h"], p["g"], p["k"])
        for key, sig in core.regs.fields().items():
            m.d.comb += sig.eq(p[key])
        m.d.sync += self.ready.eq(1)
        m.d.comb += [core.start.eq(~self.ready), core.i_valid.eq(self.iv & self.ready),
                     core.i_i.eq(self.i), core.i_q.eq(self.q),
                     self.ov.eq(core.s_valid & self.ready),
                     self.oi.eq(core.s_zk[0]), self.oq.eq(core.s_zk[1])]
        return m


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--synth", action="store_true")
    args = parser.parse_args()
    LAB.mkdir(exist_ok=True,parents=True)
    dut = IQTop()
    ports = {key:(sig,None) for key,sig in vars(dut).items() if isinstance(sig,Signal)}
    (LAB / "iqtop.il").write_text(rtlil.convert(dut,name="iqtop",ports=ports),newline="\n")
    os.environ["YOWASP_CACHE_DIR"] = str(LAB / "cache")
    yosys = Path(sys.executable).with_name("yowasp-yosys.exe")
    def run(script, log):
        with (LAB/log).open("wb") as out:
            subprocess.run([yosys,"-p",script],cwd=LAB,stdout=out,stderr=subprocess.STDOUT,check=True)
    run("read_rtlil iqtop.il; proc; opt; memory_collect; write_verilog -noattr -extmem iqtop.v; "
        "design -reset; read_verilog iqtop.v; hierarchy -check -top iqtop; proc; check -assert", "export.log")
    if args.synth:
        run("read_rtlil iqtop.il; synth_xilinx -family xc7 -top iqtop -noiopad -noclkbuf; "
            "tee -o stat.txt stat; check -assert", "synth.log")
        print((LAB / "stat.txt").read_text()[-1600:])


if __name__ == "__main__":
    main()
