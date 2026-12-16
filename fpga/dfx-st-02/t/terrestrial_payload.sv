// Fixed profile experiment: M3/GI1:8, partial A QPSK, twelve B 64QAM segments.
// The software backend must accept this profile from decoded TMCC, not guess it.
module terrestrial_payload(
 input wire clk,rst,restart,iv,input wire signed [11:0] i,q,
 output wire ov,output wire [12:0] k,output wire [1:0] phase,output wire [47:0] llrs,
 output wire frame_valid,output wire [203:0] bits,output wire [31:0] rejected,
 output wire [3:0] faults,output wire failed,equalizer_fault
);
 wire bv,hv,channel_locked;wire [12:0] bk,hk;wire signed [15:0] bi,bq,hi,hq;wire [1:0] hp;
 terrestrial core(.clk(clk),.rst(rst),.restart(restart),.iv(iv),.i(i),.q(q),
   .bv(bv),.k(bk),.bi(bi),.bq(bq),.hv(hv),.hk(hk),.hi(hi),.hq(hq),.phase(hp),
   .frame_valid(frame_valid),.bits(bits),.rejected(rejected),.faults(faults),.failed(failed),.sp_locked(channel_locked));
 wire ev;wire [12:0] ek;wire [1:0] ep;wire signed [32:0] re,im;wire [32:0] pw;
 equalize stats(.clk(clk),.rst(rst|restart),.bv(bv),.k(bk),.bi(bi),.bq(bq),
   .hv(hv),.hk(hk),.hi(hi),.hq(hq),.phase(hp),.ov(ev),.ok(ek),.op(ep),
   .real_num(re),.imag_num(im),.power(pw),.fault(equalizer_fault),.channel_locked(channel_locked));
 demap_metrics demap(.clk(clk),.rst(rst|restart),.iv(ev),.k(ek),.phase(ep),
   .mod64(ek<2592||ek>=3024),.real_num(re),.imag_num(im),.power(pw),
   .ov(ov),.ok(k),.op(phase),.llrs(llrs));
endmodule
