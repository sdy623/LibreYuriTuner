#!/usr/bin/env bash
# Stand-alone cycle simulation; never accesses a board.
set -euo pipefail
if [[ $# != 1 && $# != 3 ]]; then
    echo "usage: bash simulate.sh NEW_OUT [T_IQ_CI16LE T_REFERENCE_TS188]" >&2
    exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "$1")
case "$out/" in
    "$src/"*) echo 'Use a new directory outside the ST-02 source subtree' >&2; exit 2 ;;
esac
if [[ $# == 3 ]]; then
    iq=$(realpath -e "$2")
    ref=$(realpath -e "$3")
    test "$(wc -c < "$iq")" -eq 162539660
    test "$(wc -c < "$ref")" -eq 13860864
fi
v=$(command -v "${VERILATOR:-verilator}")
mkdir "$out"
run_case() {
    local top=$1 dir=$2
    shift 2
    cd "$dir"
    if ! "$v" --cc --exe -Wno-fatal --top-module "$top" "$@" >generate.log 2>&1; then
        tail -40 generate.log >&2; return 1
    fi
    if ! make -C obj_dir -f "V$top.mk" -j "${JOBS:-2}" >build.log 2>&1; then
        tail -40 build.log >&2; return 1
    fi
}
mkdir "$out/hp"
run_case st02_hp "$out/hp" "$src/static/st02_hp.sv" "$src/tests/faults.cpp"
./obj_dir/Vst02_hp | tee result.log

mkdir "$out/shell"
for f in "$src"/static/*.mem; do cp "$f" "$out/shell/"; done
grep -Fxv 'stub.v' "$src/static/sources.f" | sed "s|^|$src/static/|" >"$out/shell/static.f"
run_case isdb_pynq "$out/shell" -f static.f "$src/tests/inject.v" "$src/tests/abort.cpp"
# The model constructor needs a non-empty, aligned I/Q file; this test never feeds it.
printf '\0\0\0\0' >zero.iq
./obj_dir/Visdb_pynq zero.iq | tee result.log

if [[ $# == 3 ]]; then
    mkdir "$out/t"
    cp "$src"/t/*.mem "$src"/static/*.mem "$out/t/"
    sed "s|^|$src/t/|" "$src/t/sources.f" >"$out/t/t.f"
    run_case isdb_pynq "$out/t" -f t.f -f "$out/shell/static.f" "$src/tests/t_e2e.cpp"
    ./obj_dir/Visdb_pynq "$iq" "$ref" "$out/rtl.ddr" | tee result.log
fi
