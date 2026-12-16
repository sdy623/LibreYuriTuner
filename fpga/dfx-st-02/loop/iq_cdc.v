// 512-word dual-clock BRAM. Never expose asynchronous RAM data at the RP.
// sample_reset is launched by the static ADC domain on stop or ADC reset.
module iq_cdc(
    input wire adc_clk, sample_reset, sample_valid,
    input wire [15:0] sample_i, sample_q,
    input wire clk,core_reset,
    output wire online, lost, iv,
    output wire [31:0] iq
);
    (* ASYNC_REG="TRUE", SHREG_EXTRACT="NO" *) reg [1:0] rrst=3;
    always @(posedge clk or posedge sample_reset)
        if(sample_reset) rrst<=3; else rrst<={rrst[0],1'b0};
    reg [9:0] wp,rp,wg,rg;
    (* ASYNC_REG="TRUE", SHREG_EXTRACT="NO" *) reg [9:0] w1,w2,r1,r2;
    (* ASYNC_REG="TRUE", SHREG_EXTRACT="NO" *) reg [1:0] loss;
    reg overflow;
    (* ram_style="block" *) reg [31:0] mem[0:511];
    reg [31:0] read_data;
    reg read_valid;
    wire full=wg=={~r2[9:8],r2[7:0]};
    wire take=!rrst[1] && !core_reset && w2!=rg;
    assign online=!sample_reset;
    assign lost=loss[1];
    assign iv=read_valid && !core_reset && !rrst[1];
    assign iq=read_data;
    wire [9:0] wn=wp+1'b1, rn=rp+1'b1;
    always @(posedge adc_clk)
        if(!sample_reset && sample_valid && !full) mem[wp[8:0]]<={sample_q,sample_i};
    always @(posedge clk) begin
        read_valid<=take;
        if(take) read_data<=mem[rp[8:0]];
    end
    always @(posedge adc_clk) begin
        if(sample_reset) begin wp<=0; wg<=0; r1<=0; r2<=0; overflow<=0; end
        else begin
            r1<=rg; r2<=r1;
            if(sample_valid) begin
                if(full) overflow<=1;
                else begin wp<=wn; wg<=wn^(wn>>1); end
            end
        end
    end
    always @(posedge clk) begin
        if(rrst[1]) begin rp<=0; rg<=0; w1<=0; w2<=0; loss<=0; end
        else begin
            w1<=wg; w2<=w1; loss<={loss[0],overflow};
            if(take) begin rp<=rn; rg<=rn^(rn>>1); end
        end
    end
endmodule
