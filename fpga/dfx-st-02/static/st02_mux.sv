// One 51-symbol subframe repeats four times. The queues store only received
// packets. Never fill in a missing packet, or guess a service/CA filter.
module st02_mux(
    input wire clk,rst,iv,layer_b,input wire [7:0] octet,
    output reg bad,ov,last,output reg [31:0] word_out
);
    localparam [14:0] B_START=15'd1504, B_END=15'd19551; // A:8, B:96
    // 8 A + 96 B packets in five byte-wide RAMB36s, no queue depth change.
    (* ram_style="block" *) reg [7:0] prefix [0:16383];
    (* ram_style="block" *) reg [7:0] suffix [0:4095];
    (* rom_style="distributed" *) reg [1:0] slots [0:1151];
    initial $readmemh("st02_slots.mem",slots);
    reg [14:0] wa,wb,ra,rb;
    reg [7:0] ia,ib,idx;
    reg [3:0] na;
    reg [6:0] nb;
    reg [10:0] pos;
    wire [1:0] sel=slots[pos];
    wire take=!rst && !bad && (sel==0 || (sel==1 && na!=0) || (sel==2 && nb!=0));
    wire eat=take && idx==187;
    wire give_a=iv && !layer_b && ia==187;
    wire give_b=iv && layer_b && ib==187;
    wire full=layer_b ? nb==96 : na==8;
    wire wrong=(layer_b ? ib : ia)==0 && octet!=8'h47;
    reg [7:0] q0,q1,fill;
    reg suffix_q;
    wire [7:0] rd=suffix_q ? q1 : q0;
    wire [14:0] wa_mux=layer_b ? wb : wa;
    wire [14:0] ra_mux=sel==2 ? rb : ra;
    wire writing=iv && !rst && !bad && !full;
    reg read_ok,pad;
    reg [7:0] byte_no;
    always @(posedge clk) begin
        if(writing && !wa_mux[14]) prefix[wa_mux[13:0]]<=octet;
        if(writing && wa_mux[14]) suffix[wa_mux[11:0]]<=octet;
        if(take) begin
            q0<=prefix[ra_mux[13:0]];q1<=suffix[ra_mux[11:0]];suffix_q<=ra_mux[14];
        end
    end
    always @(posedge clk) begin
        read_ok<=take;
        byte_no<=idx;
        pad<=sel==0;
        case(idx)
            0:fill<=8'h47;
            1:fill<=8'h1f;
            3:fill<=8'h10;
            default:fill<=8'hff;
        endcase
        ov<=read_ok && byte_no[1:0]==3 && !bad;
        last<=read_ok && byte_no==187;
        if(read_ok) word_out<={pad ? fill : rd,word_out[31:8]};
        if(rst) begin
            wa<=0;wb<=B_START;ra<=0;rb<=B_START;ia<=0;ib<=0;idx<=0;
            na<=0;nb<=0;pos<=0;bad<=0;ov<=0;last<=0;
        end else begin
            if(iv && !bad) begin
                if(full || wrong) bad<=1;
                else if(layer_b) begin
                    wb<=wb==B_END ? B_START : wb+1'b1;
                    ib<=give_b ? 0 : ib+1'b1;
                end else begin
                    wa<=wa==B_START-1 ? 0 : wa+1'b1;
                    ia<=give_a ? 0 : ia+1'b1;
                end
            end
            case({give_a,eat && sel==1})
                2'b10:na<=na+1'b1;
                2'b01:na<=na-1'b1;
                default:;
            endcase
            case({give_b,eat && sel==2})
                2'b10:nb<=nb+1'b1;
                2'b01:nb<=nb-1'b1;
                default:;
            endcase
            if(take) begin
                idx<=eat ? 0 : idx+1'b1;
                if(eat) pos<=pos==1151 ? 0 : pos+1'b1;
                if(sel==1) ra<=ra==B_START-1 ? 0 : ra+1'b1;
                if(sel==2) rb<=rb==B_END ? B_START : rb+1'b1;
            end
        end
    end
endmodule
