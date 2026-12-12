set rxroot $::env(RX_ROOT)
set out $::env(RX_OUT)
set_param general.maxThreads 4
set_property STEPS.SYNTH_DESIGN.ARGS.RETIMING true [get_runs synth_1]
set_property -dict [list {STEPS.SYNTH_DESIGN.ARGS.MORE OPTIONS} {-fanout_limit 128}] [get_runs synth_1]
launch_runs synth_1 -jobs 3
wait_on_run synth_1
open_run synth_1
report_utilization -hierarchical -file $out/synth_hier.rpt
report_utilization -file $out/synth_util.rpt
report_clocks -file $out/clocks.rpt
report_timing_summary -file $out/synth_timing.rpt
set_property strategy Performance_ExplorePostRoutePhysOpt [get_runs impl_1]
set_property STEPS.INIT_DESIGN.TCL.POST $rxroot/cdc.tcl [get_runs impl_1]
launch_runs impl_1 -to_step write_bitstream -jobs 3
wait_on_run impl_1
open_run impl_1
report_timing_summary -delay_type min_max -report_unconstrained -file $out/route_time.rpt
report_utilization -file $out/route_util.rpt
report_route_status -file $out/route_status.rpt
report_cdc -details -file $out/cdc.rpt
report_clock_interaction -file $out/interaction.rpt
report_drc -file $out/drc.rpt
write_hw_platform -fixed -include_bit -file $out/system_top.xsa
