# Scoped to the dedicated decoder clock and the two ADI divider modes.
set core [get_clocks -of_objects [get_pins i_system_wrapper/system_i/isdb_pynq_0/s_axi_aclk]]
set sample [get_clocks -of_objects [get_pins i_system_wrapper/system_i/isdb_pynq_0/adc_clk]]
puts "ISDB domains: $core / $sample"
if {[llength $core]!=1 || [get_property PERIOD $core]!=12.5 || [llength $sample]!=2} {
    error "Check receiver clock names and divider modes"
}
foreach sc $sample {
    set lim [expr {min(12.5,[get_property PERIOD $sc])}]
    set_max_delay -datapath_only $lim -from $sc -to $core
    set_max_delay -datapath_only $lim -from $core -to $sc
}
