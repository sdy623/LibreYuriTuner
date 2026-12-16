// ISDB-T Mode 3, all 13 segments coherent. Input band k=0..5616.
// Input symbol starts at k=0, ends at k=5616. No backpressure; >=82000
// clocks between starts. Reset aborts the current symbol and acquisition.
// phase identifies the symbol whose hk/hi/hq stream is being emitted.
// Sign ROM is derived from isdb-rs 5ddbf99d ARIB pilot tables.
module sp_rx(
    input wire clk, rst, iv,
    input wire [12:0] k,
    input wire signed [15:0] i, q,
    output reg locked,
    output reg [1:0] phase,
    output reg hv,
    output reg [12:0] hk,
    output reg signed [15:0] hi, hq
);
    // Vivado 2022.2 needs an explicit packed word width for this ROM.
    reg [0:0] pilot_sign [0:1872];
    initial $readmemb("sp_sign.mem",pilot_sign);
    // Only k mod 3 == 0 can be an SP. 1873 complex points include edge CP.
    (* ram_style="block" *) reg [31:0] candidates [0:1872];
    reg [10:0] wa,ra;
    reg [31:0] rd;
    always @(posedge clk) rd <= candidates[ra];

    function automatic signed [15:0] ls;
        input signed [15:0] x;
        input neg;
        reg signed [18:0] v;
        begin v=$signed(x)*19'sd3; if(neg) v=-v; ls=(v+19'sd2)>>>2; end
    endfunction
    reg [3:0] mod12;
    reg [12:0] expected_k;
    reg receiving;
    wire [3:0] m12=(k==0)?4'd0:mod12;
    wire candidate=(m12==0 || m12==3 || m12==6 || m12==9);
    wire [1:0] hypothesis=m12==0?0:m12==3?1:m12==6?2:3;
    wire [10:0] addr=(k==0)?11'd0:wa;
    wire sign_now=pilot_sign[addr];
    wire accept=iv && (k==0 || (receiving && k==expected_k));

    reg signed [15:0] previous_i[0:3],previous_q[0:3];
    reg [3:0] previous_sign,previous_valid;
    reg signed [41:0] corr[0:3];
    reg [41:0] energy[0:3];
    reg v1,v2;
    reg [1:0] p1,p2;
    reg neg1;
    reg signed [15:0] ai,aq,bi,bq;
    reg signed [32:0] cross_value;
    reg [32:0] norm;
    wire signed [32:0] cr=$signed(ai)*$signed(bi)+$signed(aq)*$signed(bq);
    wire [32:0] en=$signed(ai)*$signed(ai)+$signed(aq)*$signed(aq)+$signed(bi)*$signed(bi)+$signed(bq)*$signed(bq);

    // Four normalized candidates, exact integer division corr*65536/energy.
    // Score 0.25 means normalized adjacent-pilot correlation 0.5.
    localparam CAPTURE=0, WAIT_PIPE=1, DIV_LOAD=2, DIVIDE=3, PICK=4,
               SELECT_PHASE=5, READ_FIRST=6, FIRST_READY=7,
               READ_RIGHT=8, RIGHT_READY=9, INTERP_LOAD=10,
               INTERP_DIV=11, OUTPUT_BIN=12, HOLD_LEFT=13;
    reg [3:0] state;
    reg [2:0] wait_cycles,streak;
    reg [1:0] trial,best_phase;
    reg [16:0] best_score;
    reg [57:0] div_num,div_quot;
    reg [42:0] div_rem;
    reg [41:0] divisor;
    reg [5:0] div_count;
    wire [42:0] div_shift={div_rem[41:0],div_num[57]};
    wire div_take=(div_shift>={1'b0,divisor});
    wire [57:0] quotient_next={div_quot[56:0],div_take};

    reg signed [15:0] left_i,left_q,right_i,right_q,val_i,val_q;
    reg [12:0] left_k,right_k,out_k;
    reg [3:0] distance,u;
    reg signed [16:0] delta_i,delta_q;
    reg [16:0] numer_i,numer_q,quot_i,quot_q;
    reg [4:0] rem_i,rem_q;
    reg [4:0] interp_count;
    reg neg_i,neg_q;
    reg signed [16:0] step_i,step_q;
    reg signed [5:0] residual_i,residual_q,error_i,error_q;
    wire [5:0] shifted_i={rem_i,numer_i[16]},shifted_q={rem_q,numer_q[16]};
    wire take_i=shifted_i>=distance,take_q=shifted_q>=distance;
    wire [16:0] next_qi={quot_i[15:0],take_i},next_qq={quot_q[15:0],take_q};
    wire [5:0] next_ri=shifted_i-(take_i?distance:0),next_rq=shifted_q-(take_q?distance:0);
    wire signed [6:0] ei=$signed(error_i)+$signed(residual_i),eq=$signed(error_q)+$signed(residual_q);
    wire signed [16:0] next_vi=$signed(val_i)+step_i+((ei>=$signed({1'b0,distance}))?17'sd1:(ei<0?-17'sd1:17'sd0));
    wire signed [16:0] next_vq=$signed(val_q)+step_q+((eq>=$signed({1'b0,distance}))?17'sd1:(eq<0?-17'sd1:17'sd0));
    integer z;
    always @(posedge clk) begin
        hv<=0; v1<=0; v2<=v1;
        p2<=p1;
        if(v1) begin cross_value<=neg1?-cr:cr; norm<=en; end
        if(v2) begin corr[p2]<=corr[p2]+cross_value;energy[p2]<=energy[p2]+norm;end
        if(accept && candidate) begin
            candidates[addr]<={ls(q,sign_now),ls(i,sign_now)};
            wa<=addr+1;
            if(k<5616) begin
                previous_i[hypothesis]<=i;previous_q[hypothesis]<=q;
                previous_sign[hypothesis]<=sign_now;previous_valid[hypothesis]<=1;
                ai<=i;aq<=q;bi<=previous_i[hypothesis];bq<=previous_q[hypothesis];
                neg1<=sign_now^previous_sign[hypothesis];p1<=hypothesis;
                v1<=k!=0 && previous_valid[hypothesis];
            end
        end
        if(accept) begin
            expected_k<=k+1;
            mod12<=(m12==11)?0:m12+1;
            if(k==5616) begin receiving<=0;state<=WAIT_PIPE;wait_cycles<=3;end
        end
        case(state)
            WAIT_PIPE: if(wait_cycles==0) begin trial<=0;best_score<=0;best_phase<=0;state<=DIV_LOAD;end
                       else wait_cycles<=wait_cycles-1;
            DIV_LOAD: begin
                div_num<=corr[trial]>0?{corr[trial],16'b0}:58'd0;
                divisor<=energy[trial];div_rem<=0;div_quot<=0;div_count<=0;state<=DIVIDE;
            end
            DIVIDE: begin
                div_num<=div_num<<1;div_rem<=div_take?div_shift-divisor:div_shift;div_quot<=quotient_next;
                if(div_count==57)state<=PICK;else div_count<=div_count+1;
            end
            PICK: begin
                if(divisor!=0 && div_quot[16:0]>best_score)begin best_score<=div_quot[16:0];best_phase<=trial;end
                if(trial==3) state<=SELECT_PHASE;
                else begin trial<=trial+1;state<=DIV_LOAD;end
            end
            SELECT_PHASE: begin
                phase<=best_phase;
                if(best_score<16384)begin locked<=0;streak<=0;state<=CAPTURE;end
                else if(streak!=0 && best_phase==((phase+2'd1)&2'b11)) begin
                    if(streak<4)streak<=streak+1;
                    if(streak>=3)begin
                        locked<=1;ra<={9'b0,best_phase};left_k<=best_phase*3;out_k<=0;state<=READ_FIRST;
                    end else state<=CAPTURE;
                end else begin locked<=0;streak<=1;state<=CAPTURE;end
            end
            READ_FIRST: state<=FIRST_READY;
            FIRST_READY: begin
                left_i<=$signed(rd[15:0]);left_q<=$signed(rd[31:16]);
                right_k<=left_k+12;ra<=ra+4;
                if(left_k!=0)state<=HOLD_LEFT;else state<=READ_RIGHT;
            end
            HOLD_LEFT: begin
                hv<=1;hk<=out_k;hi<=left_i;hq<=left_q;out_k<=out_k+1;
                if(out_k+1==left_k)state<=READ_RIGHT;
            end
            READ_RIGHT:state<=RIGHT_READY;
            RIGHT_READY:begin
                right_i<=$signed(rd[15:0]);right_q<=$signed(rd[31:16]);
                delta_i<=$signed(rd[15:0])-$signed(left_i);delta_q<=$signed(rd[31:16])-$signed(left_q);
                distance<=right_k-left_k;state<=INTERP_LOAD;
            end
            INTERP_LOAD:begin
                neg_i<=delta_i<0;neg_q<=delta_q<0;
                numer_i<=delta_i<0?-delta_i:delta_i;numer_q<=delta_q<0?-delta_q:delta_q;
                quot_i<=0;quot_q<=0;rem_i<=0;rem_q<=0;interp_count<=0;state<=INTERP_DIV;
            end
            INTERP_DIV:begin
                numer_i<=numer_i<<1;numer_q<=numer_q<<1;quot_i<=next_qi;quot_q<=next_qq;
                rem_i<=next_ri;rem_q<=next_rq;
                if(interp_count==16)begin
                    step_i<=neg_i?-$signed(next_qi):$signed(next_qi);step_q<=neg_q?-$signed(next_qq):$signed(next_qq);
                    residual_i<=neg_i?-$signed(next_ri):$signed(next_ri);residual_q<=neg_q?-$signed(next_rq):$signed(next_rq);
                    error_i<=distance>>1;error_q<=distance>>1;
                    val_i<=left_i;val_q<=left_q;u<=0;state<=OUTPUT_BIN;
                end else interp_count<=interp_count+1;
            end
            OUTPUT_BIN:begin
                hv<=1;hk<=out_k;hi<=val_i;hq<=val_q;out_k<=out_k+1;
                if(out_k==5616)state<=CAPTURE;
                else if(u+1==distance)begin
                    left_k<=right_k;left_i<=right_i;left_q<=right_q;
                    if(right_k+12<5616)begin right_k<=right_k+12;ra<=ra+4;end
                    else begin right_k<=5616;ra<=1872;end
                    if(right_k==5616)begin val_i<=right_i;val_q<=right_q;u<=u+1;end
                    else state<=READ_RIGHT;
                end else begin
                    val_i<=next_vi;val_q<=next_vq;u<=u+1;
                    error_i<=ei>=$signed({1'b0,distance})?ei-distance:ei<0?ei+distance:ei;
                    error_q<=eq>=$signed({1'b0,distance})?eq-distance:eq<0?eq+distance:eq;
                end
            end
        endcase
        if(iv && k==0)begin
            // Restart discards incomplete input/output, never stitches spectra.
            if(receiving || state!=CAPTURE)begin locked<=0;streak<=0;hv<=0;end
            state<=CAPTURE;receiving<=1;expected_k<=1;mod12<=1;wa<=1;
            previous_valid<=4'b0001;v1<=0;v2<=0;
            for(z=0;z<4;z=z+1)begin corr[z]<=0;energy[z]<=0;end
        end else if(iv && !accept)begin receiving<=0;state<=CAPTURE;locked<=0;streak<=0;hv<=0;v1<=0;v2<=0;end
        if(rst)begin
            state<=CAPTURE;receiving<=0;locked<=0;streak<=0;phase<=0;hv<=0;v1<=0;v2<=0;
            previous_valid<=0;wa<=0;ra<=0;mod12<=0;expected_k<=0;
            for(z=0;z<4;z=z+1)begin corr[z]<=0;energy[z]<=0;end
        end
    end
endmodule
