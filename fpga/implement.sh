#!/usr/bin/env bash
set -euo pipefail
export RX_ROOT=$(realpath -e "${1:?staged directory}")
export RX_OUT="$RX_ROOT/reports"
export B2_ENABLE_AUTO_CFO=1
test -f "$RX_ROOT/top-s/b2_coarse_cfo.sv"
test -d "$RX_OUT"
test ! -e "$RX_OUT/vivado.log"
cd "$RX_ROOT/hdl/projects/libresdr"
grep -Fq 'source $::env(RX_ROOT)/implement.tcl' system_project.tcl
vivado -mode batch -nojournal -source system_project.tcl -log "$RX_OUT/vivado.log"
