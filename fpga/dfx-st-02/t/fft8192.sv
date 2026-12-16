// 8192-point forward FFT, natural bin order, DFT/128 and +256 backoff phase.
// Input/output share signed integer units (current caller uses Q3 ADC counts).
// Two frames, parity-banked true dual port storage, one butterfly/clock.
module fft8192 (
    input wire clk, rst, iv, first, last,
    input wire signed [15:0] i,q,
    output reg ov,
    output reg [12:0] bin,
    output reg signed [15:0] oi,oq,
    output reg overrun
);
localparam IDLE=0, RUN=1, WAIT_STAGE=2, EMIT=3, WAIT_OUT=4;
reg [2:0] state;
reg active, inslot, loading, halted;
reg [1:0] ready;
reg [12:0] incount;
reg [3:0] stage;
reg [11:0] step;
reg [2:0] waitcount;
reg [12:0] outcount;

function automatic [12:0] reverse13(input [12:0] x);
    integer k;
    begin for(k=0;k<13;k=k+1) reverse13[k]=x[12-k]; end
endfunction
function automatic signed [15:0] sat16(input signed [43:0] v);
    begin
        if(v>32767) sat16=32767;
        else if(v < -32768) sat16=-32768;
        else sat16=v[15:0];
    end
endfunction

wire free_slot = !ready[inslot] && ((state==IDLE)||(active!=inslot));
wire begin_frame = iv && first && !loading && free_slot && !halted;
wire continue_frame = iv && !first && loading && !halted && (last==(incount==8191));
wire iw = (begin_frame && !last) || continue_frame;
wire [12:0] input_addr = reverse13(first ? 13'd0 : incount);
wire input_bank = ^input_addr;
wire [45:0] input_word = {{7{q[15]}},q,{7{i[15]}},i};

wire issue = state==RUN;
wire emit = state==EMIT;
wire [12:0] mask = (13'd1<<stage)-1;
wire [12:0] aaddr = (({1'b0,step} & ~mask)<<1) | ({1'b0,step}&mask);
wire [12:0] baddr = aaddr | (13'd1<<stage);
wire apart = ^aaddr;
wire [11:0] twaddr = ({1'b0,step}&mask) << (12-stage);
wire [11:0] addr0 = emit ? outcount[11:0] : (apart ? baddr[11:0] : aaddr[11:0]);
wire [11:0] addr1 = emit ? outcount[11:0] : (apart ? aaddr[11:0] : baddr[11:0]);

wire [45:0] r00,r01,r10,r11;
wire [45:0] r0 = active ? r10 : r00;
wire [45:0] r1 = active ? r11 : r01;
reg [35:0] tw[0:4095];
reg [35:0] bo[0:31];
reg [35:0] tq,bq;
initial begin
    $readmemh("fft_twiddle.mem",tw);
    $readmemh("fft_backoff.mem",bo);
end

reg v0,v1,v2,v3,o0,o1;
reg p0,p1,p2,p3,osel;
reg shift0,shift1,shift2;
reg [11:0] a0,b0,a1,b1,a2,b2,a3,b3;
reg [12:0] obin0,obin1;
wire [45:0] av = p0 ? r1 : r0;
wire [45:0] bv = p0 ? r0 : r1;
wire signed [22:0] ar=av[22:0],aj=av[45:23],br=bv[22:0],bj=bv[45:23];
wire signed [17:0] c=tq[17:0],s=tq[35:18];
reg signed [40:0] rr,js,rs,jc;
reg signed [22:0] ar1,aj1,ar2,aj2,tr2,tj2;
wire signed [41:0] prod_r=$signed(rr)-$signed(js)+42'sd32768;
wire signed [41:0] prod_j=$signed(rs)+$signed(jc)+42'sd32768;
wire signed [23:0] plus_r=$signed(ar2)+$signed(tr2),plus_j=$signed(aj2)+$signed(tj2);
wire signed [23:0] minus_r=$signed(ar2)-$signed(tr2),minus_j=$signed(aj2)-$signed(tj2);
reg signed [22:0] pr3,pj3,mr3,mj3;
wire [45:0] wa={pj3,pr3},wb={mj3,mr3};
wire [45:0] word0 = p3 ? wb : wa;
wire [45:0] word1 = p3 ? wa : wb;
wire [11:0] write0 = p3 ? b3 : a3;
wire [11:0] write1 = p3 ? a3 : b3;

wire [45:0] outword = osel ? r1 : r0;
wire signed [22:0] ur=outword[22:0],uj=outword[45:23];
wire signed [17:0] oc=bq[17:0],os=bq[35:18];
reg signed [40:0] orr,ojs,ors,ojc;
wire signed [43:0] xr=($signed(orr)-$signed(ojs)+44'sd32768)>>>16;
wire signed [43:0] xj=($signed(ors)+$signed(ojc)+44'sd32768)>>>16;

// The input-vs-butterfly selection is before a single physical write port.
wire input_00 = iw && !inslot && !input_bank;
wire wen_00 = input_00 || (v3 && !active);
wire [11:0] waddr_00 = input_00 ? input_addr[11:0] : write0;
wire [45:0] wdata_00 = input_00 ? input_word : word0;
fft8192_sdp bank00(.clk(clk),.wen(wen_00),.waddr(waddr_00),.wdata(wdata_00),
                    .ren(issue||emit),.raddr(addr0),.rdata(r00));
wire input_01 = iw && !inslot && input_bank;
wire wen_01 = input_01 || (v3 && !active);
wire [11:0] waddr_01 = input_01 ? input_addr[11:0] : write1;
wire [45:0] wdata_01 = input_01 ? input_word : word1;
fft8192_sdp bank01(.clk(clk),.wen(wen_01),.waddr(waddr_01),.wdata(wdata_01),
                    .ren(issue||emit),.raddr(addr1),.rdata(r01));
wire input_10 = iw && inslot && !input_bank;
wire wen_10 = input_10 || (v3 && active);
wire [11:0] waddr_10 = input_10 ? input_addr[11:0] : write0;
wire [45:0] wdata_10 = input_10 ? input_word : word0;
fft8192_sdp bank10(.clk(clk),.wen(wen_10),.waddr(waddr_10),.wdata(wdata_10),
                    .ren(issue||emit),.raddr(addr0),.rdata(r10));
wire input_11 = iw && inslot && input_bank;
wire wen_11 = input_11 || (v3 && active);
wire [11:0] waddr_11 = input_11 ? input_addr[11:0] : write1;
wire [45:0] wdata_11 = input_11 ? input_word : word1;
fft8192_sdp bank11(.clk(clk),.wen(wen_11),.waddr(waddr_11),.wdata(wdata_11),
                    .ren(issue||emit),.raddr(addr1),.rdata(r11));
always @(posedge clk) begin
    if(issue||emit) begin
        tq<=tw[twaddr];bq<=bo[outcount[4:0]];
    end
end

always @(posedge clk) begin
    if(rst) begin
        state<=IDLE;active<=0;inslot<=0;loading<=0;halted<=0;ready<=0;incount<=0;
        stage<=0;step<=0;waitcount<=0;outcount<=0;overrun<=0;ov<=0;
        v0<=0;v1<=0;v2<=0;v3<=0;o0<=0;o1<=0;
        bin<=0;oi<=0;oq<=0;
    end else begin
        v0<=issue;v1<=v0;v2<=v1;v3<=v2;
        o0<=emit;o1<=o0;ov<=o1;
        if(iv&&!halted) begin
            if(iw) begin
                if(begin_frame) begin loading<=1;incount<=1;end
                else if(last) begin loading<=0;ready[inslot]<=1;inslot<=!inslot;end
                else incount<=incount+1'b1;
            end else begin overrun<=1;halted<=1;loading<=0;end
        end
        case(state)
            IDLE: if(ready!=0) begin
                active<=!ready[0];ready[ready[0]?0:1]<=0;
                stage<=0;step<=0;state<=RUN;
            end
            RUN: if(step==4095) begin waitcount<=0;state<=WAIT_STAGE;end
                 else step<=step+1'b1;
            WAIT_STAGE: if(waitcount==3) begin
                if(stage==12) begin outcount<=0;state<=EMIT;end
                else begin stage<=stage+1'b1;step<=0;state<=RUN;end
            end else waitcount<=waitcount+1'b1;
            EMIT: if(outcount==8191) begin waitcount<=0;state<=WAIT_OUT;end
                  else outcount<=outcount+1'b1;
            WAIT_OUT: if(waitcount==2) state<=IDLE;
                      else waitcount<=waitcount+1'b1;
            default: state<=IDLE;
        endcase
        if(issue) begin
            p0<=apart;a0<=aaddr[11:0];b0<=baddr[11:0];shift0<=stage>=6;
        end
        if(v0) begin
            rr<=br*c;js<=bj*s;rs<=br*s;jc<=bj*c;
            ar1<=ar;aj1<=aj;p1<=p0;a1<=a0;b1<=b0;shift1<=shift0;
        end
        if(v1) begin
            tr2<=prod_r>>>16;tj2<=prod_j>>>16;
            ar2<=ar1;aj2<=aj1;p2<=p1;a2<=a1;b2<=b1;shift2<=shift1;
        end
        if(v2) begin
            pr3<=shift2?($signed(plus_r)+24'sd1)>>>1:plus_r;
            pj3<=shift2?($signed(plus_j)+24'sd1)>>>1:plus_j;
            mr3<=shift2?($signed(minus_r)+24'sd1)>>>1:minus_r;
            mj3<=shift2?($signed(minus_j)+24'sd1)>>>1:minus_j;
            p3<=p2;a3<=a2;b3<=b2;
        end
        if(emit) begin osel<=^outcount;obin0<=outcount;end
        if(o0) begin
            orr<=ur*oc;ojs<=uj*os;ors<=ur*os;ojc<=uj*oc;obin1<=obin0;
        end
        if(o1) begin
            oi<=sat16(xr);oq<=sat16(xj);bin<=obin1;
            if(xr>32767||xr < -32768||xj>32767||xj < -32768) overrun<=1;
        end
    end
end
endmodule

// Vivado simple dual-port RAM template: one registered read, one write.
// Same-address collision is read-first, matching the original nonblocking model.
module fft8192_sdp(input wire clk,wen,ren,
    input wire [11:0] waddr,raddr,
    input wire [45:0] wdata,
    output reg [45:0] rdata);
    (* ram_style="block" *) reg [45:0] mem [0:4095];
    always @(posedge clk) begin
        if(wen) mem[waddr]<=wdata;
        if(ren) rdata<=mem[raddr];
    end
endmodule
