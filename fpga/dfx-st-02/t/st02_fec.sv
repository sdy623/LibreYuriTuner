// Layer-local convolutional byte deinterleavers and PRBS, shared RS(204,188).
// The RS implementation is the previously exercised ISDB-S field/roots decoder.
module st02_fec (
    input wire clk, rst, iv, layer_b,
    input wire signed [7:0] llr,
    output wire ready,
    output wire ov, ob,
    output wire [7:0] octet,
    output reg bad, corrected
);
    wire vv,vb,vbad;
    wire [7:0] vo;
    wire vready, input_ready;
    assign ready=input_ready && !bad;
    st02_vit vit(.clk(clk),.rst(rst),.iv(iv && !bad),.layer_b(layer_b),.llr(llr),
                 .ready(input_ready),.ov(vv),.ob(vb),.octet(vo),.oready(vready),.bad(vbad));

    // Paths delay 17(11-j) activations, j=0..10; path 11 bypasses.
    // Merge both layers into one 2244 x 8 simple dual-port block RAM.
    localparam [14:0] PRBS=15'b000000010101001;
    function automatic [22:0] advance(input logic [14:0] state);
        logic [14:0] p;
        logic [7:0] seq;
        logic f;
        begin
            p=state;seq=0;
            for(integer i=0;i<8;i=i+1) begin
                f=p[14]^p[13];p={p[13:0],f};seq={seq[6:0],f};
            end
            advance={p,seq};
        end
    endfunction
    function automatic [10:0] skip(input logic [3:0] path);
        case(path)
            0:skip=0;1:skip=187;2:skip=357;3:skip=510;
            4:skip=646;5:skip=765;6:skip=867;7:skip=952;
            8:skip=1020;9:skip=1071;10:skip=1105;default:skip=0;
        endcase
    endfunction
    function automatic [7:0] limit(input logic [3:0] path);
        case(path)
            0:limit=186;1:limit=169;2:limit=152;3:limit=135;
            4:limit=118;5:limit=101;6:limit=84;7:limit=67;
            8:limit=50;9:limit=33;10:limit=16;default:limit=0;
        endcase
    endfunction
    reg [3:0] path [0:1];
    reg [7:0] offset [0:1][0:10];
    reg [14:0] prbs [0:1];
    reg [7:0] byte_pos [0:1];
    reg [11:0] packet_pos [0:1];
    reg [2:0] warm [0:1];
    reg [2:0] wrptr [0:1],commitptr [0:1],rdptr [0:1];
    wire pass_byte=(path[vb]==11);
    wire [7:0] ptr=pass_byte ? 8'd0 : offset[vb][path[vb]];
    wire [11:0] da=(vb ? 12'd1122 : 12'd0)+{1'b0,skip(path[vb])}+{4'd0,ptr};
    wire [22:0] nextp=advance(prbs[vb]);
    wire [2:0] pending=wrptr[vb]-rdptr[vb];
    assign vready = !bad && ((warm[vb]!=4) || (byte_pos[vb]!=0) || (pending!=4));
    wire taking=vv && vready;
    wire padend=byte_pos[vb]==203;
    wire lastpacket=packet_pos[vb]==(vb ? 12'd2591 : 12'd63);

    (* ram_style="block" *) reg [7:0] delayram [0:2243];
    reg [7:0] old_data;
    // Read-first: delay tap returns OLD A/B contents at the written address.
    always @(posedge clk) if(taking && !pass_byte) begin
        old_data<=delayram[da];
        delayram[da]<=vo;
    end
    reg dv,dl,df,bypass;
    reg [7:0] direct,mask;
    reg [10:0] qa;
    wire [7:0] dispersed=(bypass ? direct : old_data)^mask;
    (* ram_style="block" *) reg [7:0] queue [0:2047];
    always @(posedge clk) if(dv) queue[qa]<=dispersed;

    // Shared read side, selects a completed packet preferentially from A.
    // A sync byte was transmitted at the *end* of the input slot: read that
    // location first to give RS its natural high-degree-first TSP order.
    wire qa_ready=commitptr[0]!=rdptr[0], qb_ready=commitptr[1]!=rdptr[1];
    reg loading,loading_b;
    reg [7:0] pos;
    wire ir,rs_ov,rs_sop,rs_eop,rs_bad,rs_layer;
    wire [3:0] rs_fixed;
    wire [7:0] rs_byte;
    wire [7:0] tag_unused;
    reg q_valid,q_b,q_last;
    reg [7:0] q_byte;
    wire read_queue=loading && ir;
    wire [7:0] rotated=pos==0 ? 8'd203 : pos-8'd1;
    wire [1:0] rs_addr_slot=rdptr[loading_b][1:0];
    wire [10:0] ra={loading_b,rs_addr_slot,rotated};
    always @(posedge clk) if(read_queue) q_byte<=queue[ra];
    st02_rs rs(.ready(1'b1),.clk(clk),.rst(rst),.wr__data(q_byte),.ir(ir),
        .ov(rs_ov),.o(rs_byte),.sop(rs_sop),.eop(rs_eop),.iv(q_valid),
        .tag_hi(3'd0),.tag_lo({5'd0,q_b}),.bad(rs_bad),.corrected(rs_fixed),
        .otag({tag_unused,rs_layer}),.abort(1'b0));

    reg drop;
    wire good_start=rs_byte==8'h47 && !rs_bad;
    assign ov=rs_ov && !bad && (rs_sop ? good_start : !drop);
    assign ob=rs_layer;
    assign octet=rs_byte;
    always @(posedge clk) begin
        if(rst) begin
            corrected<=0;bad<=0;drop<=0;
            dv<=0;dl<=0;df<=0;bypass<=0;direct<=0;mask<=0;qa<=0;
            loading<=0;loading_b<=0;pos<=0;q_valid<=0;q_b<=0;q_last<=0;
            for(integer l=0;l<2;l=l+1) begin
                path[l]<=0;prbs[l]<=PRBS;byte_pos[l]<=0;packet_pos[l]<=0;
                warm[l]<=0;wrptr[l]<=0;commitptr[l]<=0;rdptr[l]<=0;
                for(integer j=0;j<11;j=j+1) offset[l][j]<=0;
            end
        end else begin
            corrected<=rs_ov && rs_sop && good_start && rs_fixed!=0 && !bad;
            if(vbad || (rs_ov && rs_sop && !good_start)) bad<=1;
            if(rs_ov && rs_sop) drop<=!good_start;
            dv<=taking && warm[vb]==4;
            if(taking) begin
                dl<=vb;df<=padend;bypass<=pass_byte;direct<=vo;mask<=padend ? 8'd0 : nextp[7:0];
                qa<={vb,wrptr[vb][1:0],byte_pos[vb]};
                prbs[vb]<=padend && lastpacket ? PRBS : nextp[22:8];
                path[vb]<=pass_byte ? 4'd0 : path[vb]+4'd1;
                if(!pass_byte) offset[vb][path[vb]]<=ptr==limit(path[vb]) ? 8'd0 : ptr+8'd1;
                if(padend) begin
                    byte_pos[vb]<=0;packet_pos[vb]<=lastpacket ? 12'd0 : packet_pos[vb]+12'd1;
                    if(warm[vb]==4) wrptr[vb]<=wrptr[vb]+3'd1;
                    else if(lastpacket) warm[vb]<=warm[vb]+3'd1;
                end else byte_pos[vb]<=byte_pos[vb]+8'd1;
            end
            if(dv && df) commitptr[dl]<=commitptr[dl]+3'd1;
            if(!loading && !q_valid && ir && (qa_ready || qb_ready) && !bad) begin
                loading<=1;loading_b<=!qa_ready;pos<=0;
            end
            if(q_valid && ir) begin
                q_valid<=0;
                if(q_last) rdptr[q_b]<=rdptr[q_b]+3'd1;
            end
            if(read_queue) begin
                q_valid<=1;q_b<=loading_b;q_last<=pos==203;
                if(pos==203) loading<=0; else pos<=pos+8'd1;
            end
        end
    end
endmodule

