module demod_top (
    input wire clk, core_reset, adc_clk, sample_reset, sample_valid,
    input wire signed [15:0] sample_i, sample_q,
    input wire [10:0] backend,
    output wire [1:0] kind,
    output wire online, locked, valid,
    output wire [100:0] payload,
    output wire [287:0] status
);

    wire iv,lost;
    wire [31:0] iq;
    iq_cdc fifo(.clk(clk),.core_reset(core_reset),.adc_clk(adc_clk),
        .sample_reset(sample_reset),.sample_valid(sample_valid),
        .sample_i(sample_i),.sample_q(sample_q),.online(online),
        .iv(iv),.iq(iq),.lost(lost));
    assign kind=3;
    assign valid=iv;
    assign locked=0;
    assign payload={69'd0,iq};
    assign status={45'd0,lost,242'd0};
endmodule
