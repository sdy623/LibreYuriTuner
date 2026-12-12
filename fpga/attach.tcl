# Source this file in Vivado 2022.2 with an independent COPY of the r5 BD open.
# Nothing runs on source. No save, generation, synthesis, or board operation.
# Usage: isdb_board::attach /absolute/candidate-project /absolute/top-s s
namespace eval isdb_board {}
set ::isdb_board::script_dir [file dirname [file normalize [info script]]]

proc isdb_board::one {objects label} {
    if {[llength $objects] != 1} { error "$label: expected one object, got [llength $objects]" }
    return [lindex $objects 0]
}
proc isdb_board::inside {path root} {
    set path [file normalize $path]
    set root [file normalize $root]
    if {$::tcl_platform(platform) eq "windows"} {
        set path [string tolower $path]
        set root [string tolower $root]
    }
    return [expr {$path eq $root || [string first "$root/" $path] == 0}]
}
proc isdb_board::pin {name {width 1} {direction I}} {
    set p [one [get_bd_pins -quiet $name] "pin $name"]
    set left [get_property LEFT $p]
    set right [get_property RIGHT $p]
    set actual 1
    if {$left ne "" && $right ne ""} { set actual [expr {abs($left-$right)+1}] }
    if {$actual != $width || [get_property DIR $p] ne $direction} {
        error "pin $name must be $direction, width $width"
    }
    return $p
}
proc isdb_board::same_net {a b} {
    set na [one [get_bd_nets -quiet -of_objects [get_bd_pins $a]] "net $a"]
    set nb [one [get_bd_nets -quiet -of_objects [get_bd_pins $b]] "net $b"]
    if {$na ne $nb} { error "baseline changed: $a and $b are not on the same net" }
}
proc isdb_board::config {cell key expected} {
    set c [one [get_bd_cells -quiet $cell] "cell $cell"]
    set value [get_property CONFIG.$key $c]
    if {$value ne $expected} {
        if {![string is double -strict $value] || ![string is double -strict $expected] || $value != $expected} {
            error "$cell CONFIG.$key must be $expected (got $value)"
        }
    }
}
proc isdb_board::integer {value} {
    if {[regexp -nocase {^([0-9]+)([KMG])$} $value -> n unit]} {
        return [expr {$n * (1 << (10 * (1+[string first [string toupper $unit] KMG])))}]
    }
    if {![string is wideinteger -strict $value]} { error "cannot interpret address quantity $value" }
    return [expr {$value + 0}]
}
proc isdb_board::precheck {work_root source_dir profile} {
    if {$profile ni {s t}} { error "profile must be s or t (one profile per static image)" }
    if {![file isdirectory $work_root] || ![file isdirectory $source_dir]} {
        error "candidate project and staged source directories must already exist"
    }
    set root [file normalize $work_root]
    # Deliberately refuse the established bootkit baseline and r5 build, even if
    # accidentally passed as a candidate root. Rebuild from a separately copied BD.
    foreach path [list $root [file normalize $source_dir]] {
        set lower [string tolower [string map {\\ /} $path]]
        if {[string match */pynq-bootkit/* $lower] || [string match *rev5-io-timing-r5* $lower]} {
            error "baseline/bootkit paths are read-only for this integration: $path"
        }
    }
    set directory [get_property DIRECTORY [current_project]]
    if {![inside $directory $root]} { error "open project is outside candidate root $root" }
    if {[file normalize $directory] eq [file normalize $source_dir]} {
        error "project must not be opened in the staged delivery source directory"
    }
    set bd [one [current_bd_design -quiet] "open block design"]
    set bdfile [one [get_files -quiet */${bd}.bd] "candidate BD file"]
    if {![inside [get_property NAME $bdfile] $root]} { error "BD is still outside the independent project copy" }
    set version [version -short]
    if {![string match 2022.2* $version]} { error "r5 integration is pinned to Vivado 2022.2; got $version" }
    foreach {name vlnv} {
        sys_ps7 xilinx.com:ip:processing_system7:5.5
        axi_cpu_interconnect xilinx.com:ip:axi_interconnect:2.1
        axi_ad9361 analog.com:user:axi_ad9361:1.0
        util_ad9361_adc_fifo analog.com:user:util_wfifo:1.0
        util_ad9361_divclk analog.com:user:util_clkdiv:1.0
        util_ad9361_divclk_reset xilinx.com:ip:proc_sys_reset:5.0
        sys_rstgen xilinx.com:ip:proc_sys_reset:5.0
    } {
        set c [one [get_bd_cells -quiet $name] "cell $name"]
        if {[get_property VLNV $c] ne $vlnv} { error "unexpected IP version for $name" }
    }
    config sys_ps7 PCW_FPGA0_PERIPHERAL_FREQMHZ 100.000000
    config axi_cpu_interconnect NUM_MI 6
    config axi_cpu_interconnect NUM_SI 1
    config axi_ad9361 CMOS_OR_LVDS_N 0
    config axi_ad9361 ADC_DATAPATH_DISABLE 0
    config axi_ad9361 ADC_DATAFORMAT_DISABLE 0
    config util_ad9361_adc_fifo NUM_OF_CHANNELS 4
    config util_ad9361_adc_fifo DIN_DATA_WIDTH 16
    config util_ad9361_adc_fifo DOUT_DATA_WIDTH 16
    config util_ad9361_divclk SEL_0_DIV 4
    config util_ad9361_divclk SEL_1_DIV 2
    config util_ad9361_divclk_reset C_EXT_RESET_HIGH 0
    foreach {a b} {
        sys_ps7/FCLK_CLK0 axi_cpu_interconnect/ACLK
        sys_ps7/FCLK_CLK0 axi_cpu_interconnect/S00_ACLK
        axi_ad9361/l_clk util_ad9361_adc_fifo/din_clk
        axi_ad9361/rst util_ad9361_adc_fifo/din_rst
        axi_ad9361/l_clk util_ad9361_divclk/clk
        util_ad9361_divclk/clk_out util_ad9361_adc_fifo/dout_clk
        util_ad9361_divclk/clk_out util_ad9361_divclk_reset/slowest_sync_clk
        sys_rstgen/peripheral_aresetn util_ad9361_divclk_reset/ext_reset_in
        util_ad9361_divclk_reset/peripheral_aresetn util_ad9361_adc_fifo/dout_rstn
    } { same_net $a $b }
    foreach {ch iq} {0 i0 1 q0} {
        foreach stem {data enable valid} {
            same_net axi_ad9361/adc_${stem}_${iq} util_ad9361_adc_fifo/din_${stem}_${ch}
        }
    }
    foreach p {sys_ps7/FCLK_CLK0 sys_ps7/FCLK_RESET0_N sys_rstgen/peripheral_aresetn axi_ad9361/rst
               util_ad9361_divclk/clk_out util_ad9361_divclk_reset/peripheral_reset
               util_ad9361_adc_fifo/dout_valid_0 util_ad9361_adc_fifo/dout_enable_0
               util_ad9361_adc_fifo/dout_enable_1} { pin $p 1 O }
    pin util_ad9361_adc_fifo/dout_data_0 16 O
    pin util_ad9361_adc_fifo/dout_data_1 16 O
    set space [one [get_bd_addr_spaces -quiet sys_ps7/Data] "PS7 data address space"]
    foreach seg [get_bd_addr_segs -quiet -of_objects $space] {
        set lo [integer [get_property OFFSET $seg]]
        set bytes [integer [get_property RANGE $seg]]
        if {$lo < 0x43C01000 && $lo+$bytes > 0x43C00000} { error "0x43C00000 collision with $seg" }
    }
    foreach name {isdb_pynq_0 isdb_adc_tap_0 isdb_clk80 isdb_reset80 isdb_axi_cdc isdb_zero} {
        if {[llength [get_bd_cells -quiet $name]]} { error "$name already exists; do not apply twice" }
    }
    set f [open [file join $source_dir sources.f] r]
    set lines [split [read $f] \n]
    close $f
    set files {}
    foreach line $lines {
        set name [string trim $line]
        if {$name eq "" || [string index $name 0] eq "#"} { continue }
        if {![regexp {^[A-Za-z0-9_.-]+\.(v|sv)$} $name] || [file tail $name] ne $name} {
            error "sources.f must contain one HDL basename per line: $name"
        }
        set file [file join $source_dir $name]
        if {![file isfile $file]} { error "missing staged HDL $file" }
        lappend files [file normalize $file]
    }
    if {![llength $files]} { error "empty sources.f" }
    foreach name [list isdb_pynq.v isdb_${profile}_rx.sv] {
        if {[lsearch -exact $files [file normalize [file join $source_dir $name]]] < 0} {
            error "profile source is not in sources.f: $name"
        }
    }
    return $files
}

proc isdb_board::attach {work_root source_dir profile} {
    variable script_dir
    # All checks above run before the first mutation. Any later tool error leaves
    # an unsaved candidate: close it without saving, then start with a fresh copy.
    set files [precheck $work_root $source_dir $profile]
    add_files -norecurse $files
    add_files -norecurse [file join $script_dir isdb_adc_tap.v]
    set memories [glob -nocomplain -directory $source_dir *.mem]
    if {[llength $memories]} { add_files -norecurse $memories }
    update_compile_order -fileset sources_1
    create_bd_cell -type module -reference isdb_pynq isdb_pynq_0
    set_property CONFIG.IS_S [expr {$profile eq "s" ? 1 : 0}] [get_bd_cells isdb_pynq_0]
    set slaves {}
    foreach p [get_bd_intf_pins -of_objects [get_bd_cells isdb_pynq_0]] {
        if {[string equal -nocase [file tail $p] s_axi]} { lappend slaves $p }
    }
    set s_axi [one $slaves "isdb_pynq S_AXI"]
    if {[get_property MODE $s_axi] ne "Slave" || [get_property CONFIG.PROTOCOL $s_axi] ne "AXI4LITE"} {
        error "top must expose a slave AXI4-Lite S_AXI interface"
    }
    foreach p {s_axi_aclk s_axi_aresetn adc_clk adc_rst sample_valid} { pin isdb_pynq_0/$p }
    pin isdb_pynq_0/sample_i 16
    pin isdb_pynq_0/sample_q 16
    create_bd_cell -type module -reference isdb_adc_tap isdb_adc_tap_0
    create_bd_cell -type ip -vlnv xilinx.com:ip:clk_wiz:6.0 isdb_clk80
    set_property -dict [list CONFIG.PRIM_IN_FREQ {100.000} CONFIG.PRIM_SOURCE {No_buffer} \
        CONFIG.CLKOUT1_REQUESTED_OUT_FREQ {80.000} CONFIG.USE_RESET {true} \
        CONFIG.RESET_TYPE {ACTIVE_LOW} CONFIG.USE_LOCKED {true}] [get_bd_cells isdb_clk80]
    create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 isdb_reset80
    # Reset polarity is propagated by validate_bd_design.
    create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant:1.1 isdb_zero
    set_property -dict [list CONFIG.CONST_WIDTH {1} CONFIG.CONST_VAL {0}] [get_bd_cells isdb_zero]
    create_bd_cell -type ip -vlnv xilinx.com:ip:axi_clock_converter:2.1 isdb_axi_cdc
    set_property -dict [list CONFIG.PROTOCOL {AXI4LITE} CONFIG.ADDR_WIDTH {32} \
        CONFIG.DATA_WIDTH {32} CONFIG.ACLK_ASYNC {1} CONFIG.SYNCHRONIZATION_STAGES {3}] [get_bd_cells isdb_axi_cdc]
    # Existing FCLK/reset/DMA/IIO clocking stays exactly as it was.
    set_property CONFIG.NUM_MI 7 [get_bd_cells axi_cpu_interconnect]
    connect_bd_net [get_bd_pins sys_ps7/FCLK_CLK0] [get_bd_pins isdb_clk80/clk_in1] \
        [get_bd_pins axi_cpu_interconnect/M06_ACLK] [get_bd_pins isdb_axi_cdc/s_axi_aclk]
    connect_bd_net [get_bd_pins sys_rstgen/peripheral_aresetn] \
        [get_bd_pins axi_cpu_interconnect/M06_ARESETN] [get_bd_pins isdb_axi_cdc/s_axi_aresetn]
    connect_bd_net [get_bd_pins sys_ps7/FCLK_RESET0_N] \
        [get_bd_pins isdb_clk80/resetn] [get_bd_pins isdb_reset80/ext_reset_in] [get_bd_pins isdb_reset80/aux_reset_in]
    connect_bd_net [get_bd_pins isdb_clk80/clk_out1] [get_bd_pins isdb_reset80/slowest_sync_clk] \
        [get_bd_pins isdb_pynq_0/s_axi_aclk] [get_bd_pins isdb_axi_cdc/m_axi_aclk]
    connect_bd_net [get_bd_pins isdb_clk80/locked] [get_bd_pins isdb_reset80/dcm_locked]
    connect_bd_net [get_bd_pins isdb_zero/dout] [get_bd_pins isdb_reset80/mb_debug_sys_rst]
    connect_bd_net [get_bd_pins isdb_reset80/peripheral_aresetn] \
        [get_bd_pins isdb_pynq_0/s_axi_aresetn] [get_bd_pins isdb_axi_cdc/m_axi_aresetn]
    connect_bd_intf_net [get_bd_intf_pins axi_cpu_interconnect/M06_AXI] [get_bd_intf_pins isdb_axi_cdc/S_AXI]
    connect_bd_intf_net [get_bd_intf_pins isdb_axi_cdc/M_AXI] $s_axi
    foreach {from to} {
        util_ad9361_divclk/clk_out isdb_adc_tap_0/clk
        util_ad9361_divclk/clk_out isdb_pynq_0/adc_clk
        util_ad9361_divclk_reset/peripheral_reset isdb_adc_tap_0/domain_reset
        axi_ad9361/rst isdb_adc_tap_0/rx_reset
        util_ad9361_adc_fifo/dout_valid_0 isdb_adc_tap_0/valid
        util_ad9361_adc_fifo/dout_enable_0 isdb_adc_tap_0/enable_i
        util_ad9361_adc_fifo/dout_enable_1 isdb_adc_tap_0/enable_q
        util_ad9361_adc_fifo/dout_data_0 isdb_adc_tap_0/data_i
        util_ad9361_adc_fifo/dout_data_1 isdb_adc_tap_0/data_q
        isdb_adc_tap_0/adc_rst isdb_pynq_0/adc_rst
        isdb_adc_tap_0/sample_valid isdb_pynq_0/sample_valid
        isdb_adc_tap_0/sample_i isdb_pynq_0/sample_i
        isdb_adc_tap_0/sample_q isdb_pynq_0/sample_q
    } { connect_bd_net [get_bd_pins $from] [get_bd_pins $to] }
    set segments [get_bd_addr_segs -quiet -of_objects $s_axi]
    set segment [one $segments "ISDB register address segment"]
    assign_bd_address -offset 0x43C00000 -range 4K \
        -target_address_space [get_bd_addr_spaces sys_ps7/Data] $segment
    validate_bd_design
    config isdb_reset80 C_EXT_RESET_HIGH 0
    config isdb_reset80 C_AUX_RESET_HIGH 0
    puts "ISDB $profile attached to independent candidate only: AXI 0x43C00000/4K, decoder 80 MHz. Not saved or built."
    return isdb_pynq_0
}
