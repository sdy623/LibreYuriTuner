(* black_box *) module demod_top (
    input wire clk, core_reset, adc_clk, sample_reset, sample_valid,
    input wire signed [15:0] sample_i, sample_q,
    input wire [10:0] backend,
    output wire [1:0] kind,
    output wire online, locked, valid,
    output wire [100:0] payload,
    output wire [287:0] status
);

endmodule
