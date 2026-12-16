// Estimate timing from H[k+12]*conj(H[k]) on genuine scattered pilots only.
// With +256 FFT backoff removed, positive slope means the window is late.
// Compare against +/-atan(1/32), ~3.39 samples; limit slew to one per symbol.
module timing(input wire clk,rst,hv,input wire [1:0] phase,input wire [12:0] hk,
 input wire signed [15:0] hi,hq,output reg advance,retard,output reg signed [31:0] slips);
 reg [12:0] next_k;
 reg signed [15:0] pi0,pq0;
 reg signed [42:0] re,im;
 reg signed [32:0] rr,jj;
 reg valid,done;
 wire [12:0] first_k={11'b0,phase}*13'd3;
 wire is_sp=hk<5616 && hk==((hk==0)?first_k:next_k);
 always @(posedge clk)begin
   advance<=0;retard<=0;valid<=0;done<=hv && hk==5616;
   if(hv && hk==0) begin re<=0;im<=0;next_k<=first_k;end
   if(hv && is_sp) begin
     pi0<=hi;pq0<=hq;next_k<=hk+13'd12;
     rr<=hi*pi0+hq*pq0;jj<=hq*pi0-hi*pq0;
     valid<=hk!=first_k;
   end
   if(valid) begin re<=re+{{10{rr[32]}},rr};im<=im+{{10{jj[32]}},jj};end
   if(done && re>0)begin
     if(im>(re>>>5))begin advance<=1;slips<=slips-1;end
     else if(im< -(re>>>5))begin retard<=1;slips<=slips+1;end
   end
   if(rst)begin valid<=0;done<=0;advance<=0;retard<=0;slips<=0;end
 end
endmodule
