set_param general.maxThreads 4
set out $::env(RX_OUT)
proc route_rm {mode} {
    global out
    opt_design
    report_utilization -file $out/${mode}_linked.rpt
    set pre $out/${mode}_pre.rpt
    report_drc -file $pre
    set issues [llength [get_drc_violations -quiet -filter {SEVERITY == Error || SEVERITY == "Critical Warning"}]]
    if {$issues} {
        # Opening a routed static checkpoint alongside an unplaced child can
        # trigger the route-status rule before placement has even run.
        set fp [open $pre r]
        set findings [read $fp]
        close $fp
        if {$mode eq "s" || $issues!=1 || ![regexp -line {^RTSTAT-3#1 Critical Warning[ \t]*$} $findings]} {
            error "$mode pre-place DRC gate"
        }
        puts "$mode: trace RTSTAT-3 after placement; require zero at final routing"
    }
    place_design -directive Explore
    if {$mode ne "s"} {
        # Mixed locked/unrouted checkpoints still report unbound net terminals
        # after successful placement. Record them now; require closure after route.
        report_drc -checks {RTSTAT-3} -file $out/${mode}_terminals.rpt
        report_route_status -file $out/${mode}_before_route.rpt
    }
    phys_opt_design -directive Explore
    write_checkpoint $out/${mode}_placed.dcp
    route_design -directive Explore
    phys_opt_design -directive Explore
    write_checkpoint $out/${mode}_route.dcp
    report_route_status -file $out/${mode}_status.rpt
    report_timing_summary -delay_type min_max -report_unconstrained -file $out/${mode}_time.rpt
    report_utilization -file $out/${mode}_full.rpt
    report_drc -file $out/${mode}_drc.rpt
    set fp [open $out/${mode}_drc.rpt r]
    set final_drc [read $fp]
    close $fp
    if {[regexp -line {^RTSTAT-3#|^\|[^|]+\|\s*(Error|Critical Warning)\s*\|} $final_drc]} {
        error "$mode final DRC gate"
    }
    report_cdc -details -file $out/${mode}_cdc.rpt
    report_bus_skew -file $out/${mode}_skew.rpt
    foreach {report pattern} {
        status {# of nets with routing errors\.+\s*:\s*0\s*:}
        skew {Slack \(MET\)}
    } {
        set fp [open $out/${mode}_$report.rpt r]
        set body [read $fp]
        close $fp
        if {![regexp $pattern $body] || [string match *VIOLATED* $body]} {
            error "$mode $report gate"
        }
    }
    set fp [open $out/${mode}_cdc.rpt r]
    set cdc [read $fp]
    close $fp
    if {[regexp -line {Critical.*isdb_pynq_0/} $cdc]} {error "$mode receiver critical CDC"}
    foreach delay {min max} {
        set p [get_timing_paths -delay_type $delay -max_paths 1]
        if {[llength $p]!=1 || [get_property SLACK $p]<0} {error "$mode $delay timing gate"}
    }
    if {[llength [get_drc_violations -quiet -filter {SEVERITY == Error || SEVERITY == "Critical Warning"}]]} {error "$mode DRC gate"}
}
proc route_child {path mode} {
    global out
    open_checkpoint $out/static_locked.dcp
    set rp [get_cells $path]
    if {[llength $rp]!=1 || ![get_property HD.RECONFIGURABLE $rp]} {error "Missing locked DFX1 partition"}
    read_checkpoint -cell $path $out/$mode.dcp
    route_rm $mode
    close_design
    pr_verify -full_check -file $out/${mode}_verify.rpt $out/s_route.dcp $out/${mode}_route.dcp
}
open_checkpoint $out/board.dcp
source $::env(DFX_ROOT)/rp.tcl
set_property HD.RECONFIGURABLE true [get_cells $path]
read_checkpoint -cell $path $out/s.dcp
create_pblock p_demod
add_cells_to_pblock [get_pblocks p_demod] [get_cells $path]
resize_pblock [get_pblocks p_demod] -add {
    SLICE_X34Y100:SLICE_X105Y149 SLICE_X42Y50:SLICE_X105Y99 SLICE_X54Y0:SLICE_X105Y49
    RAMB36_X3Y0:RAMB36_X5Y29 RAMB18_X3Y0:RAMB18_X5Y59
    DSP48_X2Y20:DSP48_X2Y59 DSP48_X3Y0:DSP48_X4Y59
}
set_property SNAPPING_MODE ON [get_pblocks p_demod]
# 7-series full vertical clock-region bands: restore INIT values on each load.
set_property RESET_AFTER_RECONFIG true [get_pblocks p_demod]
# The 175756 layout split the 250 MHz TDD comparator across X106 and X81.
# Start it in the new west-side strip. Guide only the two static hierarchies;
# neither hint reserves sites or constrains clocks, I/O, or the locked children.
foreach {name inst region} {
    tdd i_system_wrapper/system_i/axi_ad9361/inst/i_tdd SLICE_X26Y50:SLICE_X41Y99
    ref ref_pll SLICE_X28Y5:SLICE_X49Y45
} {
    set group [get_cells $inst]
    if {[llength $group]!=1} {error "missing static instance: $inst"}
    create_pblock p_$name
    set pb [get_pblocks p_$name]
    resize_pblock $pb -add $region
    add_cells_to_pblock $pb $group
    set_property IS_SOFT TRUE $pb
}
source $::env(RX_ROOT)/cdc.tcl
report_clocks -file $out/linked_clocks.rpt
report_utilization -pblocks [get_pblocks p_demod] -file $out/pblock.rpt
route_rm s
update_design -cell $path -black_box
lock_design -level routing
write_checkpoint $out/static_locked.dcp
close_design
foreach mode {loop t} {
    route_child $path $mode
}
pr_verify -full_check -file $out/loop_t_verify.rpt $out/loop_route.dcp $out/t_route.dcp
set f [open $out/pr_verified.txt w]
puts $f "S/loop, S/T and loop/T compared; no bitstream requested."
close $f
