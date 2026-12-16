set_param general.maxThreads 4
set_property STEPS.SYNTH_DESIGN.ARGS.RETIMING true [get_runs synth_1]
set_property -dict [list {STEPS.SYNTH_DESIGN.ARGS.MORE OPTIONS} {-fanout_limit 128}] [get_runs synth_1]
launch_runs synth_1 -jobs 3
wait_on_run synth_1
open_run synth_1
source $::env(DFX_ROOT)/save_board.tcl
