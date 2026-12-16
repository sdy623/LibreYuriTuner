set path i_system_wrapper/system_i/isdb_pynq_0/inst/u_demod
set rp [get_cells $path]
if {[llength $rp]!=1 || ![get_property IS_BLACKBOX $rp] ||
    ![regexp {^(system_isdb_pynq_0_0_)?demod_top$} [get_property REF_NAME $rp]]} {
    error "Not the expected DFX1 black box: $rp"
}
puts "DFX1 RP: $path ([get_property REF_NAME $rp])"
