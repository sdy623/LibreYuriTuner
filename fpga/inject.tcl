set rxroot $::env(RX_ROOT)
source $rxroot/attach.tcl
set isdb_board::script_dir $rxroot/board
validate_bd_design
save_bd_design
if {[catch {isdb_board::attach $rxroot $rxroot/top-s s} reason opts]} {puts [dict get $opts -errorinfo];error $reason}
if {[info exists ::env(B2_ENABLE_AUTO_CFO)] && $::env(B2_ENABLE_AUTO_CFO) eq "1"} {
    set_property CONFIG.ENABLE_AUTO_CFO 1 [get_bd_cells isdb_pynq_0]
}
# Dedicated HP0 in the same 80 MHz domain; HP1/HP2 stay with ADI.
set ps [get_bd_cells sys_ps7]
isdb_board::config sys_ps7 PCW_USE_S_AXI_HP0 0
set_property -dict [list CONFIG.PCW_USE_S_AXI_HP0 {1} CONFIG.PCW_S_AXI_HP0_DATA_WIDTH {32}] $ps
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 ts_hp
set_property -dict [list CONFIG.NUM_MI 1 CONFIG.NUM_SI 1 CONFIG.S00_HAS_REGSLICE 1] [get_bd_cells ts_hp]
foreach pin {ts_hp/ACLK ts_hp/S00_ACLK ts_hp/M00_ACLK sys_ps7/S_AXI_HP0_ACLK} {
    connect_bd_net [get_bd_pins isdb_clk80/clk_out1] [get_bd_pins $pin]
}
foreach pin {ts_hp/ARESETN ts_hp/S00_ARESETN ts_hp/M00_ARESETN} {
    connect_bd_net [get_bd_pins isdb_reset80/peripheral_aresetn] [get_bd_pins $pin]
}
set master [isdb_board::one [get_bd_intf_pins -of_objects [get_bd_cells isdb_pynq_0] -filter {MODE == Master}] "DMA master"]
connect_bd_intf_net $master [get_bd_intf_pins ts_hp/S00_AXI]
connect_bd_intf_net [get_bd_intf_pins ts_hp/M00_AXI] [get_bd_intf_pins sys_ps7/S_AXI_HP0]
set ddr [isdb_board::one [get_bd_addr_segs sys_ps7/S_AXI_HP0/HP0_DDR_LOWOCM] "HP0 DDR segment"]
assign_bd_address -offset 0 -range 1G -target_address_space [get_bd_addr_spaces -of_objects $master] $ddr
validate_bd_design
save_bd_design
