// Coherent QPSK/64QAM max-log llrs decisions from exact equalizer statistics.
// No division: distances omit the common |Y|^2 term. sqrt(2)/sqrt(42) Q16.
// LLR sign is ln P(bit=0)/P(bit=1); b0 is the low byte of llrs.
// Default scales target the recorded 12-bit ADC profile, not arbitrary gain.
module demap_metrics #(parameter integer SHIFT_QPSK=33, SHIFT_QAM64=35) (
 input wire clk,rst,iv,mod64,input wire [12:0] k,input wire [1:0] phase,
 input wire signed [32:0] real_num,imag_num,input wire [32:0] power,
 output reg ov,output reg [12:0] ok,output reg [1:0] op,output reg [47:0] llrs
);
 reg v1,v2,v3,m1,m2,m3;
 reg [12:0] k1,k2,k3;reg [1:0] p1,p2,p3;
 reg signed [52:0] ui,uq;
 reg [32:0] pow1;
 reg signed [56:0] di[0:4],dq[0:4];
 reg neg_i,neg_q;
 reg signed [56:0] i0[0:2],i1[0:2],q0[0:2],q1[0:2];
 wire signed [56:0] pwide=$signed({24'b0,pow1})<<<16;
 wire signed [56:0] uwi=ui[52] ? -$signed({{4{ui[52]}},ui}) : $signed({{4{ui[52]}},ui});
 wire signed [56:0] uwq=uq[52] ? -$signed({{4{uq[52]}},uq}) : $signed({{4{uq[52]}},uq});
 wire signed [19:0] scale=mod64?20'sd424719:20'sd92682;
 function automatic signed [56:0] distance(input signed [56:0] p,u,input integer a);
   reg signed [56:0] pterm,uterm;
   begin
     case(a)
       0:begin pterm=(p<<<5)+(p<<<4)+p;uterm=(u<<<3)+(u<<<2)+(u<<<1);end
       1:begin pterm=(p<<<4)+(p<<<3)+p;uterm=(u<<<3)+(u<<<1);end
       2,4:begin pterm=p;uterm=u<<<1;end
       3:begin pterm=(p<<<3)+p;uterm=(u<<<2)+(u<<<1);end
     endcase
     distance=a==4?pterm+uterm:pterm-uterm;
   end
 endfunction
 // For nonnegative u and P the best opposite sign always has |a|=1.
 // Gray magnitude labels do not depend on sign. Restore sign only for bit 0.
 function automatic signed [56:0] lesser(input signed [56:0] a,b);
   lesser=a<b?a:b;
 endfunction
 wire signed [56:0] io_min=lesser(di[0],di[1]),ii_min=lesser(di[2],di[3]);
 wire signed [56:0] qo_min=lesser(dq[0],dq[1]),qi_min=lesser(dq[2],dq[3]);
 wire signed [56:0] ni=lesser(io_min,ii_min),nq=lesser(qo_min,qi_min);
 function automatic [7:0] quant(input signed [56:0] x,input mode);
   reg signed [57:0] value,mag,rounded;integer shift;
   begin
     shift=mode?SHIFT_QAM64:SHIFT_QPSK;
     value={x[56],x};mag=value<0?-value:value;
     rounded=(mag+(58'sd1<<<(shift-1)))>>>shift;
     if(rounded>127)rounded=127;
     quant=value<0?-rounded[7:0]:rounded[7:0];
   end
 endfunction
 integer a;
 always @(posedge clk)begin
   v1<=iv;m1<=mod64;k1<=k;p1<=phase;pow1<=power;
   ui<=real_num*scale;
   uq<=imag_num*scale;
   v2<=v1;m2<=m1;k2<=k1;p2<=p1;
   neg_i<=ui[52];neg_q<=uq[52];
   for(a=0;a<5;a=a+1)begin
     di[a]<=m1?distance(pwide,uwi,a):pwide-(a<4?(uwi<<<1):-(uwi<<<1));
     dq[a]<=m1?distance(pwide,uwq,a):pwide-(a<4?(uwq<<<1):-(uwq<<<1));
   end
   v3<=v2;m3<=m2;k3<=k2;p3<=p2;
   i0[0]<=neg_i?di[4]:ni;i1[0]<=neg_i?ni:di[4];
   q0[0]<=neg_q?dq[4]:nq;q1[0]<=neg_q?nq:dq[4];
   i0[1]<=io_min;i1[1]<=ii_min;
   q0[1]<=qo_min;q1[1]<=qi_min;
   i0[2]<=lesser(di[0],di[2]);i1[2]<=lesser(di[1],di[3]);
   q0[2]<=lesser(dq[0],dq[2]);q1[2]<=lesser(dq[1],dq[3]);
   ov<=v3;ok<=k3;op<=p3;
   llrs[7:0]<=quant(i1[0]-i0[0],m3);llrs[15:8]<=quant(q1[0]-q0[0],m3);
   llrs[23:16]<=m3?quant(i1[1]-i0[1],m3):0;llrs[31:24]<=m3?quant(q1[1]-q0[1],m3):0;
   llrs[39:32]<=m3?quant(i1[2]-i0[2],m3):0;llrs[47:40]<=m3?quant(q1[2]-q0[2],m3):0;
   if(rst)begin ov<=0;v1<=0;v2<=0;v3<=0;end
 end
endmodule
