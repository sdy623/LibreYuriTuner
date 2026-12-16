#!/usr/bin/env bash
# Experimental offline route from a prepared Rev.5 HDL tree. No image output.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "usage: bash implement.sh PREPARED_R5_HDL NEW_OUT" >&2; exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
hdl=$(realpath -e "$1")
out=$(realpath -m "$2")
repo=$(realpath "$src/../..")
case "$out/" in
    "$hdl/"*|"$repo/"*) echo 'Build outside the input trees' >&2; exit 2 ;;
esac
command -v vivado >/dev/null
python3 -B "$src/check_sources.py"
mkdir "$out"
export DFX_ROOT="$out/source" RX_ROOT="$out/r5" RX_OUT="$out"
export B2_ENABLE_AUTO_CFO=1 ADI_MAX_OOC_JOBS=3
unset DFX_RESUME_T
mkdir "$DFX_ROOT"
cp -r "$src"/{s,t,loop,static,*.tcl} "$DFX_ROOT/"
python3 -B "$src/../stage_r5.py" "$hdl" "$RX_ROOT"
cp "$DFX_ROOT"/static/* "$RX_ROOT/top-s/"
grep -Fq 'isdb_${profile}_rx.sv' "$RX_ROOT/attach.tcl"
sed -i 's/isdb_${profile}_rx.sv/stub.v/' "$RX_ROOT/attach.tcl"
cp "$DFX_ROOT/board.tcl" "$RX_ROOT/implement.tcl"
cd "$DFX_ROOT"
vivado -mode batch -nojournal -log "$out/rm.log" -source synth.tcl
for mode in s loop t; do test -s "$out/$mode.dcp"; done
cd "$RX_ROOT/hdl/projects/libresdr"
vivado -mode batch -nojournal -log "$out/board.log" -source system_project.tcl
test -s "$out/board.dcp"
cd "$DFX_ROOT"
vivado -mode batch -nojournal -log "$out/impl.log" -source impl.tcl
test -s "$out/pr_verified.txt"
for mode in loop t; do
    grep -Fq "PR_VERIFY: check points $out/s_route.dcp and $out/${mode}_route.dcp are compatible" "$out/${mode}_verify.rpt"
done
grep -Fq "PR_VERIFY: check points $out/loop_route.dcp and $out/t_route.dcp are compatible" "$out/loop_t_verify.rpt"
printf '%s\n' 'PASS routed-only candidate; see timing, constraints, DRC and PR reports. No image produced.'
