// PYNQ integration boundary for the frozen stable ISDB-S receiver.
// Samples and sample_* are adc_clk domain. All other outputs are clk domain.
// Global reset must reset both domains; release synchronously in each domain.
module isdb_s_rx (
    input wire clk, rst, adc_clk, adc_rst,
    input wire sample_valid,
    input wire signed [15:0] sample_i, sample_q,
    input wire sample_expected,
    input wire sample_discontinuity,
    output wire sample_online,
    output wire locked,
    output wire [31:0] errors, adc_losses, tmcc_errors, rs_bad, packets,
    output wire [31:0] tdata,
    output wire [22:0] tuser,
    output wire tvalid, tlast,
    output wire [31:0] ts_drops,ts_errors,rx_overruns,adc_restarts,
    output wire [44:0] monitor,
    input wire tready
);
    // No masking with sample_online: real ADC losses must remain observable.
    // adc_losses already contains core-domain Gray-counter snapshots plus
    // samples discarded by the core-domain drain barrier. Do not recross it.
    radio receiver (.monitor(monitor),
        .clk(clk), .rst(rst), .adc_clk(adc_clk), .adc_rst(adc_rst),
        .adc_iv(sample_valid), .adc_i(sample_i), .adc_q(sample_q),
        .adc_expected(sample_expected), .adc_discontinuity(sample_discontinuity),
        .adc_online(sample_online),
        .rx_locked(locked), .rx_losses(errors), .adc_losses(adc_losses),
        .rx_tmcc_errors(tmcc_errors), .rx_failed(rs_bad),
        .ts_packets_out(packets),
        .tdata(tdata), .tuser(tuser), .tvalid(tvalid), .tlast(tlast),
        .tready(tready), .tkeep(),
        .adc_missing(), .adc_received(), .adc_dropped(), .adc_discarded(),
        .adc_events(), .adc_overruns(), .adc_delivered(), .adc_restarts(adc_restarts),
        .adc_catchups(), .adc_peak(), .rx_rejected(), .rx_overruns(rx_overruns),
        .rx_packets(), .rx_level(), .rx_peak(), .ts_packets_in(),
        .ts_dropped_bytes(), .ts_dropped_packets(ts_drops), .ts_protocol_errors(ts_errors),
        .ts_gaps(), .ts_input_stalls(), .ts_output_stalls(), .ts_level()
    );
endmodule
