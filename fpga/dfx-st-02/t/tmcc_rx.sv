// M3 coherent TMCC, fixed isdb-rs 5ddbf99d layout and DSC convention.
// Input band k=0..5616 ascending per symbol, no missing or repeated carriers.
// 52 carriers are combined; soft negative -> bit 1. B0 output forced to zero.
// rst high synchronously clears the entire epoch, including differential history.
module tmcc_rx(
    input wire clk, rst, iv,
    input wire [12:0] k,
    input wire signed [15:0] i,q,
    output reg frame_valid,
    output reg [203:0] bits,
    output reg [31:0] rejected,
    output reg soft_valid,
    output reg signed [39:0] soft_value
);
  reg hit;
  reg [5:0] addr;
  always @* begin
    hit=0; addr=0;
    case(k)
      13'd70: begin hit=1; addr=6'd0; end
      13'd133: begin hit=1; addr=6'd1; end
      13'd233: begin hit=1; addr=6'd2; end
      13'd410: begin hit=1; addr=6'd3; end
      13'd476: begin hit=1; addr=6'd4; end
      13'd587: begin hit=1; addr=6'd5; end
      13'd697: begin hit=1; addr=6'd6; end
      13'd787: begin hit=1; addr=6'd7; end
      13'd947: begin hit=1; addr=6'd8; end
      13'd1033: begin hit=1; addr=6'd9; end
      13'd1165: begin hit=1; addr=6'd10; end
      13'd1289: begin hit=1; addr=6'd11; end
      13'd1319: begin hit=1; addr=6'd12; end
      13'd1474: begin hit=1; addr=6'd13; end
      13'd1537: begin hit=1; addr=6'd14; end
      13'd1637: begin hit=1; addr=6'd15; end
      13'd1814: begin hit=1; addr=6'd16; end
      13'd1880: begin hit=1; addr=6'd17; end
      13'd1991: begin hit=1; addr=6'd18; end
      13'd2101: begin hit=1; addr=6'd19; end
      13'd2191: begin hit=1; addr=6'd20; end
      13'd2351: begin hit=1; addr=6'd21; end
      13'd2437: begin hit=1; addr=6'd22; end
      13'd2569: begin hit=1; addr=6'd23; end
      13'd2693: begin hit=1; addr=6'd24; end
      13'd2723: begin hit=1; addr=6'd25; end
      13'd2878: begin hit=1; addr=6'd26; end
      13'd2941: begin hit=1; addr=6'd27; end
      13'd3041: begin hit=1; addr=6'd28; end
      13'd3218: begin hit=1; addr=6'd29; end
      13'd3284: begin hit=1; addr=6'd30; end
      13'd3395: begin hit=1; addr=6'd31; end
      13'd3505: begin hit=1; addr=6'd32; end
      13'd3595: begin hit=1; addr=6'd33; end
      13'd3755: begin hit=1; addr=6'd34; end
      13'd3841: begin hit=1; addr=6'd35; end
      13'd3973: begin hit=1; addr=6'd36; end
      13'd4097: begin hit=1; addr=6'd37; end
      13'd4127: begin hit=1; addr=6'd38; end
      13'd4282: begin hit=1; addr=6'd39; end
      13'd4345: begin hit=1; addr=6'd40; end
      13'd4445: begin hit=1; addr=6'd41; end
      13'd4622: begin hit=1; addr=6'd42; end
      13'd4688: begin hit=1; addr=6'd43; end
      13'd4799: begin hit=1; addr=6'd44; end
      13'd4909: begin hit=1; addr=6'd45; end
      13'd4999: begin hit=1; addr=6'd46; end
      13'd5159: begin hit=1; addr=6'd47; end
      13'd5245: begin hit=1; addr=6'd48; end
      13'd5377: begin hit=1; addr=6'd49; end
      13'd5501: begin hit=1; addr=6'd50; end
      13'd5531: begin hit=1; addr=6'd51; end
      default: begin end
    endcase
  end
  reg signed [15:0] previous_i[0:51],previous_q[0:51];
  reg [51:0] seen;
  reg first_stage, second_stage;
  reg signed [15:0] ci,cq,pi,pq;
  reg signed [31:0] dot_i,dot_q;
  reg signed [39:0] acc;
  reg [5:0] count;
  wire signed [32:0] product_sum=$signed({dot_i[31],dot_i})+$signed({dot_q[31],dot_q});
  always @(posedge clk) begin
    soft_valid<=0;
    first_stage<=0;
    second_stage<=first_stage;
    if(iv && hit) begin
      ci<=i; cq<=q; pi<=previous_i[addr]; pq<=previous_q[addr];
      previous_i[addr]<=i; previous_q[addr]<=q;
      first_stage<=seen[addr];
      seen[addr]<=1;
    end
    if(first_stage)begin dot_i<=ci*pi;dot_q<=cq*pq;end
    if(second_stage)begin
      acc<=acc+product_sum;count<=count+1;
    end
    if(iv && k==5616)begin
      soft_value<=acc;
      soft_valid<=count==52;
      acc<=0;count<=0;
    end
    if(rst)begin
      seen<=0;first_stage<=0;second_stage<=0;acc<=0;count<=0;
      soft_value<=0;soft_valid<=0;
    end
  end

  reg [203:0] shift;
  wire [203:0] next_shift={shift[202:0],soft_value[39]};
  reg [7:0] fill;
  reg [19:0] head;
  reg [183:0] word,snapshot;
  reg [81:0] syndrome;
  reg [6:0] si;
  reg [7:0] degree;
  reg [4:0] dm,dj,votes;
  reg parity,changed;
  reg [2:0] iteration;
  reg [1:0] state;
  localparam IDLE=0,CHECK=1,VOTE=2,FINISH=3;
  localparam [81:0] POLY=82'h0308c0111011401440411;
  wire [81:0] next_syn={syndrome[80:0],1'b0}^
                    ((word[183-si]^syndrome[81])?POLY:82'b0);
  function [7:0] difference(input [4:0] n);
    begin
      case(n)
      5'd0: difference=8'd5;
      5'd1: difference=8'd10;
      5'd2: difference=8'd20;
      5'd3: difference=8'd39;
      5'd4: difference=8'd40;
      5'd5: difference=8'd47;
      5'd6: difference=8'd78;
      5'd7: difference=8'd80;
      5'd8: difference=8'd91;
      5'd9: difference=8'd94;
      5'd10: difference=8'd103;
      5'd11: difference=8'd139;
      5'd12: difference=8'd156;
      5'd13: difference=8'd160;
      5'd14: difference=8'd182;
      5'd15: difference=8'd188;
      5'd16: difference=8'd206;
        default:difference=0;
      endcase
    end
  endfunction
  wire signed [10:0] raw_index=$signed({3'b0,degree})+
            $signed({3'b0,difference(dj)})-$signed({3'b0,difference(dm)});
  wire [8:0] index_mod=raw_index<0 ? raw_index+273 :
                         raw_index>=273 ? raw_index-273 : raw_index;
  wire bit_at=index_mod<184 ? snapshot[index_mod] : 1'b0;
  wire check_parity=parity^bit_at;
  wire [5:0] vote_total={1'b0,votes}+check_parity;
  wire flip=vote_total>8;
  always @(posedge clk)begin
    frame_valid<=0;
    if(soft_valid)begin
      shift<=next_shift;
      if(fill<204)fill<=fill+1;
      if(fill>=203 && (next_shift[202:187]==16'h35ee || next_shift[202:187]==16'hca11))begin
        if(state==IDLE && next_shift[186:184]==0)begin
          head<={1'b0,next_shift[202:184]};
          word<=next_shift[183:0];syndrome<=0;si<=0;
          iteration<=0;state<=CHECK;
        end else rejected<=rejected+1;
      end
    end
    case(state)
      CHECK:begin
        syndrome<=next_syn;
        if(si==101)begin
          if(next_syn==word[81:0])begin
            bits<={head,word};frame_valid<=1;state<=IDLE;
          end else if(iteration==4)begin
            rejected<=rejected+1;state<=IDLE;
          end else begin
            snapshot<=word;degree<=0;dm<=0;dj<=0;votes<=0;parity<=0;changed<=0;
            state<=VOTE;iteration<=iteration+1;
          end
        end else si<=si+1;
      end
      VOTE:begin
        if(dj==16)begin
          parity<=0;dj<=0;
          if(dm==16)begin
            word[degree]<=snapshot[degree]^flip;
            changed<=changed|flip;
            dm<=0;votes<=0;
            if(degree==183)state<=FINISH;
            else degree<=degree+1;
          end else begin dm<=dm+1;votes<=vote_total;end
        end else begin parity<=check_parity;dj<=dj+1;end
      end
      FINISH:begin
        if(!changed)begin rejected<=rejected+1;state<=IDLE;end
        else begin si<=0;syndrome<=0;state<=CHECK;end
      end
      default: begin end
    endcase
    if(rst)begin
      shift<=0;fill<=0;head<=0;word<=0;snapshot<=0;syndrome<=0;si<=0;
      degree<=0;dm<=0;dj<=0;votes<=0;parity<=0;changed<=0;iteration<=0;state<=IDLE;
      bits<=0;frame_valid<=0;rejected<=0;
    end
  end
endmodule

