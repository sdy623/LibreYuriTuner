set_param general.maxThreads 4
set root $::env(DFX_ROOT)
set out $::env(RX_OUT)
if {![string match 2022.2* [version -short]]} { error "ST-02 is pinned to Vivado 2022.2" }
foreach mode {loop s t} {
    cd $root/$mode
    create_project -in_memory -part xc7z020clg400-2
    set f [open sources.f]
    foreach src [split [string trim [read $f]] "\n"] {
        if {[file extension $src] eq ".sv"} {read_verilog -sv $src} else {read_verilog $src}
    }
    close $f
    set f [open clocks.xdc w]
    puts $f {create_clock -name core -period 12.500 [get_ports clk]}
    puts $f {create_clock -name sample -period 25.000 [get_ports adc_clk]}
    puts $f {set_max_delay -datapath_only 12.500 -from [get_clocks sample] -to [get_clocks core]}
    puts $f {set_max_delay -datapath_only 12.500 -from [get_clocks core] -to [get_clocks sample]}
    close $f
    read_xdc clocks.xdc
    synth_design -top demod_top -part xc7z020clg400-2 -mode out_of_context -retiming -fanout_limit 128
    report_utilization -hierarchical -file $out/${mode}_hier.rpt
    report_utilization -file $out/${mode}_util.rpt
    report_timing_summary -file $out/${mode}_synth_time.rpt
    # The linked board provides actual clock definitions and CDC constraints.
    reset_timing
    write_checkpoint $out/$mode.dcp
    close_project
}
