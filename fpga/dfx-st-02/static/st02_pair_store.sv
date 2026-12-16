// One bank of 2304 pairs. The 2048+256 split prevents an inferred
// 4096-deep memory consuming four RAMB36s. No latency change on the read.
module st02_pair_store(
    input wire clk, input wire [1:0] we,input wire [11:0] wa,ra,
    input wire [31:0] wd,input wire re,output wire [31:0] q
);
    (* ram_style="block" *) reg [31:0] main_ram[0:2047];
    (* ram_style="block" *) reg [31:0] last_ram[0:255];
    reg [31:0] main_q, last_q;
    reg last;
    always @(posedge clk) begin
        if(we[0] && !wa[11]) main_ram[wa[10:0]][15:0]<=wd[15:0];
        if(we[1] && !wa[11]) main_ram[wa[10:0]][31:16]<=wd[31:16];
        if(we[0] && wa[11]) last_ram[wa[7:0]][15:0]<=wd[15:0];
        if(we[1] && wa[11]) last_ram[wa[7:0]][31:16]<=wd[31:16];
        if(re) begin
            main_q<=main_ram[ra[10:0]];
            last_q<=last_ram[ra[7:0]];
            last<=ra[11];
        end
    end
    assign q=last ? last_q : main_q;
endmodule
