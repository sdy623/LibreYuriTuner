report_utilization -hierarchical -file $::env(RX_OUT)/static_hier.rpt
source $::env(DFX_ROOT)/rp.tcl
write_checkpoint $::env(RX_OUT)/board.dcp
