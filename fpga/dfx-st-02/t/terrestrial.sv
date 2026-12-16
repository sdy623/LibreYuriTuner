`define TRACK_WINDOW
// Mode 3 / GI 1:8 receive core. ADC strobes are synchronous to clk.
// Pulse restart on any discontinuity. No Rust parameters or position hints.
module terrestrial(
 input wire clk,rst,restart,iv,input wire signed [11:0] i,q,
 output wire cp_locked,output wire [13:0] offset,output wire signed [23:0] cfo,
 output wire win_v,win_first,win_last,output wire signed [15:0] win_i,win_q,
 output wire fv,output wire [12:0] bin,output wire signed [15:0] fi,fq,
 output wire integer_locked,output wire signed [5:0] shift,
 output wire signed [13:0] best,runner,output wire failed,
 output wire bv,output wire [12:0] k,output wire signed [15:0] bi,bq,
 output wire sp_locked,output wire [1:0] phase,
 output wire hv,output wire [12:0] hk,output wire signed [15:0] hi,hq,
 output wire soft_valid,output wire signed [39:0] soft_value,
 output wire frame_valid,output wire [203:0] bits,output wire [31:0] rejected,
 output wire [3:0] faults,output wire signed [31:0] slips);
 wire reset= rst | restart;
`ifdef TRACK_WINDOW
 wire advance,retard;
 timing loop_filter(.clk(clk),.rst(reset),.hv(hv),.phase(phase),.hk(hk),.hi(hi),.hq(hq),
   .advance(advance),.retard(retard),.slips(slips));
`else
 assign slips=0;
`endif
 front capture(.clk(clk),.rst(rst),.abort(restart),.iv(iv),.i(i),.q(q),
`ifdef TRACK_WINDOW
  .advance(advance),.retard(retard),
`endif
  .locked(cp_locked),.overrun(faults[0]),.offset(offset),.cfo(cfo),
  .fft_valid(win_v),.fft_first(win_first),.fft_last(win_last),.fft_i(win_i),.fft_q(win_q));
 fft8192 fft(.clk(clk),.rst(reset),.iv(win_v),.first(win_first),.last(win_last),
  .i(win_i),.q(win_q),.ov(fv),.bin(bin),.oi(fi),.oq(fq),.overrun(faults[1]));
 integer_rx coarse(.clk(clk),.rst(reset),.iv(fv),.bin(bin),.i(fi),.q(fq),
  .ov(bv),.k(k),.oi(bi),.oq(bq),.locked(integer_locked),.shift(shift),
  .best(best),.runner(runner),.failed(failed),.overrun(faults[2]),.clip(faults[3]));
 sp_rx pilots(.clk(clk),.rst(reset),.iv(bv),.k(k),.i(bi),.q(bq),.locked(sp_locked),
  .phase(phase),.hv(hv),.hk(hk),.hi(hi),.hq(hq));
 wire decoded;
 tmcc_rx control(.clk(clk),.rst(reset),.iv(bv),.k(k),.i(bi),.q(bq),
  .frame_valid(decoded),.bits(bits),.rejected(rejected),.soft_valid(soft_valid),.soft_value(soft_value));
 assign frame_valid=decoded && integer_locked && sp_locked && !failed && !(|faults);
endmodule
