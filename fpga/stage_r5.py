"""Prepare a fresh r5 HDL copy for Vivado. Does not run Vivado or modify the base."""
from pathlib import Path
import shutil
import sys

def stage(source,out):
    source=source.resolve(strict=True)
    out=out.resolve()
    here=Path(__file__).resolve().parent
    if out==source or source in out.parents or here in out.parents:
        raise ValueError("Use a new sibling outside the r5 source and FPGA tree")
    project=Path("projects/libresdr")
    proj=source/project
    script=(proj/"system_project.tcl").read_text(encoding="utf8")
    prefix,marker,_=script.partition("\nadi_project_run libresdr")
    if not marker or "inject.tcl" in (proj/"system_bd.tcl").read_text(encoding="utf8"):
        raise ValueError("Expected an unmodified LibreSDR r5 project")
    if not list(proj.glob("*.xdc")):
        raise ValueError("Missing board constraints")
    out.mkdir()
    for sub in ("library","scripts","projects/scripts","projects/common"):
        shutil.copytree(source/sub,out/"hdl"/sub)
    target=out/"hdl"/project
    shutil.copytree(proj/"include",target/"include")
    for item in [*proj.glob("*.xdc"),*proj.glob("*.tcl"),proj/"system_top.v"]:
        shutil.copyfile(item,target/item.name)
    for name in ("board","top-s"):
        shutil.copytree(here/name,out/name)
    for name in ("inject.tcl","attach.tcl","cdc.tcl","implement.tcl"):
        shutil.copyfile(here/name,out/name)
    with (target/"system_bd.tcl").open("a",encoding="utf8",newline="\n") as f:
        f.write("\nsource $::env(RX_ROOT)/inject.tcl\n")
    (target/"system_project.tcl").write_text(prefix+"\nsource $::env(RX_ROOT)/implement.tcl\n",
                                            encoding="utf8",newline="\n")
    (out/"reports").mkdir()
    print("Staged only:",out)

if __name__=="__main__":
    if len(sys.argv)!=3:
        raise SystemExit("stage_r5.py PATH_TO_R5_HDL NEW_WORK_DIRECTORY")
    stage(Path(sys.argv[1]),Path(sys.argv[2]))
