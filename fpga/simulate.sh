#!/usr/bin/env bash
# Only build and simulate RTL. No board tools or network.
set -euo pipefail
cd "$(dirname "$0")"
src=$PWD
out=$(realpath -m "${1:?give a new build directory}")
mkdir "$out"
v=${VERILATOR:-verilator}
cd "$src/top-s"
build() {
  local top=$1 tb=$2
  shift 2
  "$v" --cc --exe -Wno-fatal --top-module "$top" --Mdir "$out/$top" "$@" "$src/tests/$tb.cpp" >"$out/$top.log" 2>&1 || { tail -30 "$out/$top.log"; return 1; }
  make -C "$out/$top" -f "V$top.mk" -j "${JOBS:-3}" >>"$out/$top.log" 2>&1 || { tail -30 "$out/$top.log"; return 1; }
}
build ts_fifo fifo_tb ts_fifo.v
"$out/ts_fifo/Vts_fifo"
build ts_dma dma_tb --public-flat-rw ts_dma.v
"$out/ts_dma/Vts_dma"
build isdb_pynq bridge -GIS_S=1 -GSTREAM_VERSION=2 -GENABLE_AUTO_CFO=1 -f sources.f
printf '\0\0\0\0' > "$out/zero.iq"
printf 'r 0\nr 8\nr 12\nr 64\nr 68\nr 768\n' | "$out/isdb_pynq/Visdb_pynq" "$out/zero.iq" > "$out/readback.txt"
diff -u <(printf '%d\n' 0x49534442 1 40000000 0x54535232 32768 0x53594d31) "$out/readback.txt"
echo 'PASS Monitor-02 SYM1 AXI identity and sample format'
