// Mode 3 GI 1/8. Acquire on 104 AC1 + edge CP, 31 symbol transitions.
// Each differential product p contributes sign(Re(p^2 * exp(-j*pi*d/2))).
// Removing the expected d*45 deg/symbol avoids a per-bin complex accumulator.
module integer_rx(
 input wire clk,rst,iv, input wire [12:0] bin, input wire signed [15:0] i,q,
 output reg ov,output reg [12:0] k,output reg signed [15:0] oi,oq,
 output reg locked,output reg signed [5:0] shift,
 output reg signed [13:0] best,runner,output reg failed,overrun,clip);
 reg [12:0] mask[0:104];
 initial $readmemh("ac1.mem",mask);
 // Store only the occupied band and 16 search bins on either edge.
 wire [31:0] sample,prev;
 reg [12:0] idx,expected;
 reg [11:0] ptr;
 reg [6:0] tone;
 reg [5:0] candidate,sym;
 reg [2:0] rot;
 reg signed [13:0] score[0:32],acc;
 reg signed [32:0] re,im;
 localparam IDLE=0,READ=1,MUL=2,VOTE=3,COMMIT=4,DECIDE=5,BAND=6,TAIL=7;
 reg [2:0] state;
 wire signed [5:0] trial=$signed(candidate)-6'sd16;
 wire [12:0] addr=(state==BAND) ? idx-13'd2808+{{7{shift[5]}},shift} :
                                   mask[tone]+{{7{trial[5]}},trial};
 wire signed [15:0] x=sample[15:0],y=sample[31:16],u=prev[15:0],v=prev[31:16];
 wire [32:0] ar=re[32] ? -re:re, ai=im[32] ? -im:im;
 wire zero=trial[0] ? (ar==0 || ai==0) : (ar==ai);
 wire negative=(trial[0] ? (re[32]^im[32]) : (ar<ai)) ^ trial[1];
 wire signed [13:0] vote=zero ? 14'sd0 : (negative ? -14'sd1:14'sd1);
 // Single read port per memory. First symbol seeds history; abort needs no RAM clear.
 wire [12:0] waddr=bin+13'd2824;
 wire [12:0] raddr=addr+13'd2824;
 // Keep the registered RAM read inside the storage boundary. Otherwise Vivado
 // absorbs sample/prev into downstream DSPs and leaves asynchronous LUTRAM.
 (* keep_hierarchy="yes" *) integer_sdp #(.DEPTH(5649),.AW(13)) band_store(
   .clk(clk),.wen(iv && state==IDLE && waddr<=5648),.waddr(waddr),.wdata({q,i}),
   .ren(state==READ || state==BAND),.raddr(raddr),.rdata(sample));
 (* keep_hierarchy="yes" *) integer_sdp #(.DEPTH(3465),.AW(12)) past_store(
   .clk(clk),.wen(state==MUL),.waddr(ptr),.wdata(sample),
   .ren(state==READ),.raddr(ptr),.rdata(prev));
 // Complex rotation by -pi*shift*symbol/4. The unknown initial common
 // phase is absorbed by the channel estimate and cancels in differential TMCC.
 reg output_pending,rotate_pending;
 reg [12:0] tag,rotate_tag;
 reg [2:0] rotate_phase;
 wire signed [16:0] sx={x[15],x},sy={y[15],y};
 wire signed [16:0] sum=sx+sy, diff=sy-sx;
 reg signed [33:0] plus,minus;
 reg signed [16:0] base_x,base_y;
 wire signed [17:0] a=rotate_phase[0] ? plus[32:15] : {base_x[16],base_x};
 wire signed [17:0] b=rotate_phase[0] ? minus[32:15] : {base_y[16],base_y};
 wire signed [17:0] rx=rotate_phase[2] ? (rotate_phase[1] ? -b:-a) : (rotate_phase[1] ? b:a);
 wire signed [17:0] ry=rotate_phase[2] ? (rotate_phase[1] ? a:-b) : (rotate_phase[1] ? -a:b);
 function automatic [15:0] sat(input signed [17:0] z);
   sat=z>32767 ? 16'h7fff : (z < -32768 ? 16'h8000 : z[15:0]);
 endfunction
 always @(posedge clk) begin
   ov<=rotate_pending;
   rotate_pending<=output_pending;
   output_pending<=state==BAND;
   tag<=idx;
   if(output_pending) begin
     plus<=sum*17'sd23170+34'sd16384;
     minus<=diff*17'sd23170+34'sd16384;
     base_x<=sx;base_y<=sy;rotate_tag<=tag;rotate_phase<=rot;
   end
   if(rotate_pending) begin
     k<=rotate_tag; oi<=sat(rx);oq<=sat(ry);
     if(rx>32767 || rx < -32768 || ry>32767 || ry < -32768) clip<=1;
   end
   if(iv) begin
     if(state!=IDLE || bin!=expected) overrun<=1;
     expected<=bin+1'b1;
     if(bin==8191 && state==IDLE && !failed) begin
       idx<=0;ptr<=0;candidate<=0;tone<=0;acc<=0;
       state<=locked ? BAND:READ;
     end
   end
   case(state)
     READ:state<=MUL;
     MUL:begin re<=x*u+y*v; im<=y*u-x*v; state<=VOTE;end
     VOTE:begin
       if(sym!=0)acc<=acc+vote;
       if(tone==104) state<=COMMIT;
       else begin tone<=tone+1'b1; ptr<=ptr+1'b1;state<=READ;end
     end
     COMMIT:begin
       score[candidate]<=acc;
       if(sym==31) begin
         if(acc>best) begin runner<=best;best<=acc;shift<=trial;end
         else if(acc>runner) runner<=acc;
       end
       if(candidate==32) begin
         sym<=sym+1'b1;
         state<=(sym==31)? DECIDE:IDLE;
       end else begin
         // On the first pass no score is read (RAM may be stale after reset).
         candidate<=candidate+1'b1; ptr<=ptr+1'b1;tone<=0;
         acc<=(sym==0) ? 0:score[candidate+1'b1];state<=READ;
       end
     end
     DECIDE:begin
       if(best>600 && best-runner>200) locked<=1;
       else failed<=1;
       state<=IDLE;
     end
     BAND:begin
       if(idx==5616) state<=TAIL;
       else idx<=idx+1'b1;
     end
     TAIL:begin state<=IDLE;rot<=rot+shift[2:0];end
     default: ;
   endcase
   if(iv && bin==8191 && state==IDLE && sym!=0 && !locked)acc<=score[0];
   if(rst) begin
     state<=IDLE;expected<=0;sym<=0;rot<=0;locked<=0;failed<=0;overrun<=0;
     best<=-14'sd4096;runner<=-14'sd4096;shift<=0;output_pending<=0;rotate_pending<=0;ov<=0;clip<=0;
     idx<=0;tone<=0;ptr<=0;candidate<=0;
   end
 end
endmodule

module integer_sdp #(parameter DEPTH=5649,AW=13)(
 input wire clk,wen,ren,input wire [AW-1:0] waddr,raddr,
 input wire [31:0] wdata,output reg [31:0] rdata);
 (* ram_style="block" *) reg [31:0] mem[0:DEPTH-1];
 always @(posedge clk) begin
   if(wen) mem[waddr]<=wdata;
   if(ren) rdata<=mem[raddr];
 end
endmodule
