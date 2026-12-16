// Fixed-profile ISDB-T soft-input depuncture and shared 64-way Viterbi.
// 512-bit blocks, 112 look-ahead, frame-end flush. A/B paths never share metrics.
module st02_vit (
    input wire clk, rst, iv, layer_b,
    input wire signed [7:0] llr,
    output wire ready,
    output wire ov, ob,
    output wire [7:0] octet,
    input wire oready,
    output reg bad
);
    localparam integer BLOCK=512, LOOK=112, DEPTH=BLOCK+LOOK;
    localparam integer WIDTH=14;
    reg expected_b;
    reg [14:0] nllr;
    reg [7:0] symbol;
    reg [1:0] phase;
    reg signed [7:0] saved_x;
    wire last_llr = expected_b ? nllr==15'd27647 : nllr==15'd767;
    wire last_frame = last_llr && symbol==8'd203;
    wire step = phase!=0;
    reg [9:0] held_count [0:1];
    reg [10:0] wptr_b;
    reg [9:0] wptr_a;
    wire [10:0] wptr = expected_b ? wptr_b : {1'b0,wptr_a};
    wire [9:0] occupancy = held_count[expected_b] + 10'd1;
    wire launch = step && ((occupancy==10'(DEPTH)) || last_frame);

    reg signed [WIDTH-1:0] pm_a [0:63];
    reg signed [WIDTH-1:0] pm_b [0:63];
    wire signed [WIDTH-1:0] curr [0:63];
    wire signed [WIDTH-1:0] next_pm [0:63];
    wire [63:0] survivors;
    wire signed [8:0] x = (phase==1) ? {saved_x[7],saved_x} :
                         (phase==3) ? {llr[7],llr} : 9'sd0;
    wire signed [8:0] y = (phase!=3) ? {llr[7],llr} : 9'sd0;
    wire signed [9:0] xp={{1{x[8]}},x}, yp={{1{y[8]}},y};
    wire signed [9:0] both_plus = xp+yp, plus_minus=xp-yp;
    wire signed [9:0] score [0:3];
    assign score[0]=both_plus;
    assign score[1]=plus_minus;
    assign score[2]=-plus_minus;
    assign score[3]=-both_plus;
    function automatic logic greater(
        input logic signed [WIDTH-1:0] a,b
    );
        logic signed [WIDTH-1:0] diff;
        begin diff=a-b; greater=diff>0; end
    endfunction
    generate for(genvar ns=0;ns<64;ns=ns+1) begin : acs
        localparam integer P=(ns%32)*2;
        localparam logic [6:0] WIN={6'(ns),1'b0};
        localparam logic [1:0] XY={^(WIN & 7'o171),^(WIN & 7'o133)};
        wire signed [9:0] ms=score[XY];
        wire signed [WIDTH-1:0] ext={{(WIDTH-10){ms[9]}},ms};
        wire signed [WIDTH-1:0] a=curr[P]+ext;
        wire signed [WIDTH-1:0] b=curr[P+1]-ext;
        assign curr[ns]=expected_b ? pm_b[ns] : pm_a[ns];
        assign survivors[ns]=greater(b,a);
        assign next_pm[ns]=survivors[ns] ? b : a;
    end endgenerate

    // Simple dual-port banks: concurrent ACS writes and backwards reads.
    // 1024 × 64 + 2048 × 64, 6 RAMB36 in 7-series x36 SDP configuration.
    (* ram_style="block" *) reg [63:0] hist_a [0:1023];
    (* ram_style="block" *) reg [63:0] hist_b [0:2047];
    reg [63:0] hist_ra,hist_rb;
    localparam [2:0] IDLE=0, MAX_SCAN=1, PRIME=3, TRACE=4, EMIT=5;
    reg [2:0] tracing;
    reg tr_b;
    reg [10:0] tr_addr;
    reg [9:0] tr_rem,tr_emit;
    reg [5:0] tr_state;
    wire accept = iv && ready;
    wire put = accept && step && layer_b==expected_b;
    assign ready = !rst && !bad && tracing!=MAX_SCAN &&
                   !(launch && tracing!=IDLE);

    wire issue=(tracing==PRIME) || (tracing==TRACE && tr_rem!=10'd1);
    always @(posedge clk) begin
        if(put && !expected_b) hist_a[wptr_a]<=survivors;
        if(issue && !tr_b) hist_ra<=hist_a[tr_addr[9:0]];
    end
    always @(posedge clk) begin
        if(put && expected_b) hist_b[wptr_b]<=survivors;
        if(issue && tr_b) hist_rb<=hist_b[tr_addr];
    end
    wire [63:0] hist_r=tr_b ? hist_rb : hist_ra;
    wire tr_bit=tr_state[5];
    wire tr_odd=hist_r[tr_state];
    wire [9:0] tr_index=tr_rem-10'd1;
    reg [7:0] pack;
    wire [7:0] packed_bit={tr_bit,pack[7:1]};
    (* ram_style="distributed" *) reg [7:0] blockbuf [0:77];
    reg [6:0] out_pos;
    wire [6:0] out_end=tr_emit[9:3]-7'd1;
    assign ov=(tracing==EMIT);
    assign ob=tr_b;
    assign octet=blockbuf[out_pos];

    // Pipelined serial max-state reduction. Lowest-numbered state wins ties,
    // exactly as the reference. Modulo-14 comparisons preserve ordering:
    // past six trellis steps the paths can all share their history, so
    // the score spread is at most six times two max branch magnitudes.
    reg [6:0] scan;
    reg signed [WIDTH-1:0] candidate,best;

    always @(posedge clk) begin
        if (rst) begin
            expected_b<=0;nllr<=0;symbol<=0;phase<=0;saved_x<=0;
            wptr_a<=0;wptr_b<=0;held_count[0]<=0;held_count[1]<=0;bad<=0;
            tracing<=IDLE;tr_b<=0;tr_addr<=0;tr_state<=0;tr_rem<=0;tr_emit<=0;
            scan<=0;candidate<=0;best<=0;
            out_pos<=0;pack<=0;
            for(integer i=0;i<64;i=i+1) begin
                pm_a[i]<=i==0 ? 14'sd0 : -14'sd4096;
                pm_b[i]<=i==0 ? 14'sd0 : -14'sd4096;
            end
        end else begin
            if (accept && layer_b!=expected_b) bad<=1;
            if (accept && layer_b==expected_b) begin
                if(phase==0) saved_x<=llr;
                phase <= (expected_b ? phase==3 : phase==2) ? 2'd0 : phase+2'd1;
                if(last_llr) begin
                    nllr<=0;expected_b<=!expected_b;
                    if(expected_b) symbol<=symbol==203 ? 8'd0 : symbol+8'd1;
                end else nllr<=nllr+15'd1;
            end
            if(put) begin
                if(expected_b) wptr_b<=wptr_b+11'd1; else wptr_a<=wptr_a+10'd1;
                held_count[expected_b]<=launch ? (last_frame ? 10'd0 : 10'(LOOK)) : occupancy;
                for(integer i=0;i<64;i=i+1)
                    if(expected_b) pm_b[i]<=next_pm[i]; else pm_a[i]<=next_pm[i];
            end
            case(tracing)
                IDLE: if(put && launch) begin
                    tracing<=MAX_SCAN;scan<=0;tr_addr<=wptr;tr_b<=expected_b;
                    tr_rem<=occupancy;tr_emit<=last_frame ? occupancy : 10'(BLOCK);
                end
                MAX_SCAN: begin
                    candidate<=tr_b ? pm_b[scan[5:0]] : pm_a[scan[5:0]];
                    scan<=scan+7'd1;
                    if(scan!=0 && (scan==1 || greater(candidate,best))) begin
                        best<=candidate;tr_state<=scan[5:0]-6'd1;
                    end
                    if(scan==64) tracing<=PRIME;
                end
                PRIME: begin tr_addr<=tr_addr-11'd1;tracing<=TRACE;end
                TRACE: begin
                    tr_addr<=tr_addr-11'd1;tr_rem<=tr_index;
                    tr_state<={tr_state[4:0],tr_odd};
                    pack<=packed_bit;
                    if(tr_rem<=tr_emit && tr_index[2:0]==0)
                        blockbuf[tr_index[9:3]]<=packed_bit;
                    if(tr_rem==1) begin tracing<=EMIT;out_pos<=0;end
                end
                EMIT: if(oready) begin
                    if(out_pos==out_end) tracing<=IDLE;
                    else out_pos<=out_pos+7'd1;
                end
                default: begin tracing<=IDLE;bad<=1;end
            endcase
        end
    end
endmodule

