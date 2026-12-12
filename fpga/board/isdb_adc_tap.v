// Receive-only fanout of the r5 util_wfifo output. Original IIO path is untouched.
// ADI data-format/IQ registers remain owned by the Linux driver.
module isdb_adc_tap (
    (* X_INTERFACE_INFO="xilinx.com:signal:clock:1.0 clk CLK", X_INTERFACE_PARAMETER="ASSOCIATED_RESET adc_rst:domain_reset" *)
    input wire clk,
    (* X_INTERFACE_INFO="xilinx.com:signal:reset:1.0 domain_reset RST", X_INTERFACE_PARAMETER="POLARITY ACTIVE_HIGH" *)
    input wire domain_reset,
    (* X_INTERFACE_INFO="xilinx.com:signal:reset:1.0 rx_reset RST", X_INTERFACE_PARAMETER="POLARITY ACTIVE_HIGH" *)
    input wire rx_reset,
    input wire valid,
    input wire enable_i, enable_q,
    input wire [15:0] data_i, data_q,
    (* X_INTERFACE_INFO="xilinx.com:signal:reset:1.0 adc_rst RST", X_INTERFACE_PARAMETER="POLARITY ACTIVE_HIGH" *)
    output wire adc_rst,
    output wire sample_valid,
    output wire signed [15:0] sample_i, sample_q
);
    // RF reset originates in the interface clock domain. Assert immediately,
    // release after two sample-clock edges. Consumers use this as active-high
    // reset in their sample-clocked processes.
    wire reset_request = domain_reset | rx_reset;
    (* ASYNC_REG="TRUE", SHREG_EXTRACT="NO" *) reg [1:0] reset_pipe = 2'b11;
    always @(posedge clk or posedge reset_request)
        if (reset_request) reset_pipe <= 2'b11;
        else reset_pipe <= {reset_pipe[0], 1'b0};
    assign adc_rst = reset_pipe[1];
    assign sample_valid = valid & enable_i & enable_q & ~adc_rst;
    // No <<4 or >>4: ad_datafmt is right-aligned; correction may use all 16 bits.
    assign sample_i = data_i;
    assign sample_q = data_q;
endmodule
