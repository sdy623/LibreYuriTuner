// One independent synchronous read per physical copy. On a collision the
// caller sees the pre-write sample, as in the original nonblocking RTL.
(* keep_hierarchy = "yes" *)
module dfx_history(
    input wire clk, we, re,
    input wire [11:0] wr_addr, rd_addr,
    input wire [31:0] wr_data,
    output reg [31:0] rd_data
);
    (* ram_style="block" *) reg [31:0] samples [4095:0];
    initial $readmemb("radio-85.mem", samples);
    always @(posedge clk) begin
        if (we) samples[wr_addr] <= wr_data;
        if (re) rd_data <= samples[rd_addr];
    end
endmodule
