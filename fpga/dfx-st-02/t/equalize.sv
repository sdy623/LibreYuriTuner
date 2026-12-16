// Same-symbol channel match and division-free coherent equalizer statistics.
// Input Y and H are signed integer16, identically scaled (DFT/128 in this profile).
// Outputs are exact: Re/Im(Y*conj(H)), |H|^2; no rounding or saturation.
// Each symbol must contain k=0..5616, then hk=0..5616. Neither input stalls.
// A sticky fault suppresses outputs until reset; no stale symbol reuse.
module equalize (
 input wire clk,rst,bv,input wire [12:0] k,input wire signed [15:0] bi,bq,
 input wire hv,input wire [12:0] hk,input wire signed [15:0] hi,hq,
 input wire [1:0] phase,input wire channel_locked,
 output reg ov,output reg [12:0] ok,output reg [1:0] op,
 output reg signed [32:0] real_num,imag_num,output reg [32:0] power,
 output reg fault
);
 reg [12:0] next_k,next_h;
 reg complete;
 wire [31:0] y;
 reg signed [15:0] hr,hi_r;
 reg read_valid,mul_valid;
 reg [12:0] read_k,mul_k;
 reg [1:0] read_p,mul_p;
 reg signed [31:0] rr,ii,ir,ri,hh,hv2;
 // Before SP acquisition the core emits bands without H. Replace only a
 // whole unmatched band; once locked, overlapping symbols are an error.
 wire abandon=bv && k==0 && next_k==0 && next_h==0 && !channel_locked;
 wire bad_band=bv && (k!=next_k || (complete && !abandon) || next_h!=0);
 wire bad_h=hv && (!complete || hk!=next_h || bv || !channel_locked);
 wire bad=bad_band|bad_h;
 payload_sdp spectrum(.clk(clk),.wen(bv && !fault && !bad),.ren(hv),
   .waddr(k),.raddr(hk),.wdata({bq,bi}),.rdata(y));
 always @(posedge clk) begin
   ov<=mul_valid && !fault && !bad;
   ok<=mul_k;op<=mul_p;
   real_num<=$signed({rr[31],rr})+$signed({ii[31],ii});
   imag_num<=$signed({ir[31],ir})-$signed({ri[31],ri});
   power<={1'b0,hh}+{1'b0,hv2};
   mul_valid<=read_valid && !fault && !bad;
   mul_k<=read_k;mul_p<=read_p;
   rr<=$signed(y[15:0])*hr;ii<=$signed(y[31:16])*hi_r;
   ir<=$signed(y[31:16])*hr;ri<=$signed(y[15:0])*hi_r;
   hh<=hr*hr;hv2<=hi_r*hi_r;
   read_valid<=hv && !fault && !bad;
   if(hv)begin hr<=hi;hi_r<=hq;read_k<=hk;read_p<=phase;end
   if(bv && !fault && !bad)begin
     next_k<=k==5616?0:k+1'b1;
     if(abandon)complete<=0;
     if(k==5616)complete<=1;
   end
   if(hv && !fault && !bad)begin
     next_h<=hk==5616?0:hk+1'b1;
     if(hk==5616)complete<=0;
   end
   if(bad)fault<=1;
   if(rst)begin
     ov<=0;read_valid<=0;mul_valid<=0;complete<=0;
     next_k<=0;next_h<=0;fault<=0;
   end
 end
endmodule

// Keep the RAM template independent of control/reset and datapath assignments.
// Vivado 2022.2 otherwise rejects ram_style and maps this cache into LUTRAM.
module payload_sdp #(parameter DEPTH=5617,AW=13)(
 input wire clk,wen,ren,input wire [AW-1:0] waddr,raddr,
 input wire [31:0] wdata,output reg [31:0] rdata);
 (* ram_style="block" *) reg [31:0] mem[0:DEPTH-1];
 always @(posedge clk)begin
   if(wen)mem[waddr]<=wdata;
   if(ren)rdata<=mem[raddr];
 end
endmodule
