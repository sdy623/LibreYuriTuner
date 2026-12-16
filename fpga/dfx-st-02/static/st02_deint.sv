// ST-02 M3/GI=1/8, A QPSK K3 / B 64QAM K2.
// DDR rows hold frequency-deinterleaved carriers, grouped by equal delay.
// A command and all its beats complete before the next command is issued.
module st02_deint (
    input wire clk, rst, cv, input wire [62:0] sample, input wire fv,
    output wire iv, layer_b, output wire [7:0] llr, input wire ready, output reg bad,
    output wire req, wr, output wire [23:0] addr, output wire [3:0] len,
    input wire grant, output wire wvalid, output reg [31:0] wdata, input wire wready,
    input wire rvalid, input wire [31:0] rdata
);
    localparam [9:0] ROWS = 576;
    localparam [12:0] BWORDS = 6912;
    localparam [12:0] LAST_WORD = 7103;
    function automatic [9:0] next_row(input [9:0] row);
        next_row = (row == ROWS-1) ? 10'd0 : row+10'd1;
    endfunction
    function automatic [9:0] back(input [9:0] row, input [9:0] delta);
        back = (row < delta) ? (row+ROWS-delta) : row-delta;
    endfunction
    function automatic [23:0] row_base(input [9:0] row);
        row_base = ({14'd0,row} << 15) - ({14'd0,row} << 12); // 28 KiB
    endfunction
    function automatic [11:0] b_pair(input [6:0] grup, input [4:0] pair_idx);
        b_pair = ({5'd0,grup} << 4) + ({5'd0,grup} << 3) + {7'd0,pair_idx};
    endfunction
    // i % 96 for 0..383. Only 4 possible ranks in each delay group.
    function automatic [1:0] a_rank(input [8:0] i);
        a_rank = i >= 288 ? 2'd3 : i >= 192 ? 2'd2 : i >= 96 ? 2'd1 : 2'd0;
    endfunction
    function automatic [6:0] a_group(input [8:0] i);
        case (a_rank(i))
            2'd3: a_group = 7'(i - 9'd288);
            2'd2: a_group = 7'(i - 9'd192);
            2'd1: a_group = 7'(i - 9'd96);
            default: a_group = i[6:0];
        endcase
    endfunction

    // One ROM identifies data carriers; a second reverses Table 3-13.
    (* rom_style="block" *) reg [3:0] mask [0:5616];
    (* rom_style="block" *) reg [8:0] inverse_map [0:383];
    initial begin
        $readmemh("data_mask.mem", mask);
        $readmemh("inverse_m3.mem", inverse_map);
    end
    reg [12:0] input_k;
    reg [8:0] sub_k, rank;
    reg [3:0] seg;
    reg [1:0] phase;
    reg started, prelock_end;
    reg [8:0] count_before_lock;
    reg tracking;
    reg stage0_valid, stage1_valid, stage0_start, stage0_end, stage1_end;
    reg [1:0] phase0;
    reg [3:0] mask0, seg0, seg1;
    reg [47:0] soft0, soft1;
    reg [8:0] unrandom;
    always @(posedge clk) begin
        if (cv) begin
            mask0 <= mask[sample[60:48]];
            phase0 <= sample[62:61];
            seg0 <= seg;
            soft0 <= sample[47:0];
            stage0_start <= sub_k == 0;
            stage0_end <= input_k == 5616;
        end
        if (stage0_valid && mask0[phase0]) begin
            unrandom <= inverse_map[stage0_start ? 9'd0 : rank];
            soft1 <= soft0;
            seg1 <= seg0;
        end
        stage0_valid <= cv && !rst && !bad;
        stage1_valid <= stage0_valid && mask0[phase0] && !rst && !bad;
        stage1_end <= stage0_valid && stage0_end && !rst && !bad;
        if (rst) rank <= 0;
        else if (stage0_valid) begin
            if (stage0_start) rank <= mask0[phase0] ? 9'd1 : 9'd0;
            else if (mask0[phase0]) rank <= rank+9'd1;
        end
    end

    // Each pair of B carriers is stored in three 32-bit banks. The middle bank
    // is written in halfwords from successive carriers; 32-bit bursts on DDR.
    (* ram_style="block" *) reg [31:0] in_a [0:191];
    wire [9:0] unrotate0 = {1'b0,unrandom}+{6'd0,seg1};
    wire [8:0] unrotate = unrotate0 >= 384 ? 9'(unrotate0-10'd384) : unrotate0[8:0];
    wire [6:0] bg = 7'(12*unrotate[2:0])+{3'd0,seg1}-7'd1;
    wire [11:0] write_pair = b_pair(bg,unrotate[8:4]);
    wire [7:0] write_a = {a_group(unrandom),a_rank(unrandom)>=2};
    wire write_a_upper = 1'(a_rank(unrandom));
    always @(posedge clk) begin
        if (stage1_valid && seg1==0 && !write_a_upper) in_a[write_a][15:0] <= soft1[15:0];
        if (stage1_valid && seg1==0 &&  write_a_upper) in_a[write_a][31:16] <= soft1[15:0];
    end

    localparam [2:0] IDLE=0, PLAN=1, ADDRESS=2, SIZE=3, COMMAND=4, XFER=5, ZERO=6;
    reg [2:0] state;
    reg capture_full, writing;
    reg [9:0] write_row, read_row, input_age;
    reg [6:0] group_num;
    reg read_b;
    reg [12:0] word_num;
    reg [6:0] group_word;
    reg [3:0] remaining, cmd_len;
    reg [23:0] cmd_addr;
    reg [9:0] planned_delay;
    reg [1:0] packing;
    reg [11:0] mem_pos;
    wire busy_write = writing && state != IDLE;
    assign req = state == COMMAND && !rst;
    assign wr = writing;
    assign addr = cmd_addr;
    assign len = cmd_len;
    assign wvalid = state == XFER && writing && !rst;
    wire write_beat = wvalid && wready;
    wire read_beat = state == XFER && !writing && rvalid;
    wire zero_beat = state == ZERO;
    wire take = write_beat || read_beat || zero_beat;
    wire [6:0] group_length = read_b ? 7'd72 : 7'd2;
    wire group_end = !writing && group_word == group_length-7'd1;
    wire finish_read = group_end && group_num==95 && read_b;
    wire finish_write = writing && word_num==LAST_WORD;
    wire [10:0] pending = write_row < read_row ? ({1'b0,write_row}+11'd576-{1'b0,read_row}) :
                            ({1'b0,write_row}-{1'b0,read_row});
    // Delay groups are numbered by pre-time-deinterleave i mod 96. 5*i mod
    // 96 gives the common delay for all lanes in the group.
    wire [8:0] group_times_five = {2'd0,group_num} + ({2'd0,group_num} << 2);
    wire [6:0] group_mod = 7'(group_times_five >= 384 ? group_times_five-9'd384 :
                               group_times_five >= 288 ? group_times_five-9'd288 :
                               group_times_five >= 192 ? group_times_five-9'd192 :
                               group_times_five >= 96 ? group_times_five-9'd96 : group_times_five);
    wire [6:0] inv_delay = 7'd95-group_mod;
    // K3 selects I=4 at M3 (K3 is the TMCC encoding, not the delay).
    wire [9:0] delay = read_b ? (10'd204 + ({3'd0,inv_delay} << 1)) :
                                 ({3'd0,inv_delay} << 2);
    wire [9:0] fetch_row = back(read_row,planned_delay);
    wire [23:0] write_offset = {9'd0,word_num,2'b00};
    wire [23:0] read_offset = read_b ? (({17'd0,group_num} << 8) + ({17'd0,group_num} << 5) +
                                  {15'd0,group_word,2'b00}) :
                                  (24'd27648 + {14'd0,group_num,3'b000} + {15'd0,group_word,2'b00});
    wire [9:0] op_row = writing ? write_row : fetch_row;
    wire [23:0] offset = writing ? write_offset : read_offset;
    // Row base and 4KiB-crossing checks are separated by a register. Form
    // the page number independently: rows are always 7 pages and aligned.
    wire [11:0] op_page = 12'(row_base(op_row)>>12) + offset[23:12];
    wire [12:0] rem_words = writing ? (LAST_WORD + 13'd1 - word_num) :
                             {6'd0,group_length}-{6'd0,group_word};
    wire [10:0] page_words = 11'd1024-{1'b0,cmd_addr[11:2]};
    wire [4:0] step_size = rem_words < 16 ? 5'(rem_words) : 5'd16;
    wire [4:0] burst_size = page_words < {6'd0,step_size} ? 5'(page_words) : step_size;

    // Holding registered BRAM read outputs gives stable WDATA under backpressure.
    wire [11:0] wpair_next = (write_beat && packing==2) ? mem_pos+12'd1 : mem_pos;
    wire [7:0] aword_next = 8'(word_num-BWORDS+(write_beat?13'd1:13'd0));
    reg [31:0] in_aq;
    wire [31:0] in_lq,in_mq,in_hq;
    wire low=stage1_valid && seg1!=0 && !unrotate[3];
    wire high=stage1_valid && seg1!=0 && unrotate[3];
    st02_pair_store first_pair(clk,{low,low},write_pair,wpair_next,soft1[31:0],1'b1,in_lq);
    st02_pair_store middle_pair(clk,{high,low},write_pair,wpair_next,{soft1[15:0],soft1[47:32]},1'b1,in_mq);
    st02_pair_store last_pair(clk,{high,high},write_pair,wpair_next,soft1[47:16],1'b1,in_hq);
    always @(posedge clk) in_aq<=in_a[aword_next];
    always @* begin
        case (packing)
            2'd0: wdata = in_lq;
            2'd1: wdata = in_mq;
            default: wdata = in_hq;
        endcase
        if (word_num >= BWORDS) wdata = in_aq;
    end

    (* ram_style="block" *) reg [31:0] out_a [0:191];
    wire [31:0] rd_value=zero_beat ? 32'd0 : rdata;
    always @(posedge clk) if (!writing && take && !read_b) out_a[mem_pos[7:0]]<=rd_value;
    wire put_pair=!writing && take && read_b;
    reg emitting;
    wire start_emit = state != IDLE && take && finish_read;
    wire begin_write = state==IDLE && capture_full && !bad;
    wire begin_read = state==IDLE && !capture_full && !emitting && tracking && pending!=0 && !bad;

    // Receive control. A producer cannot be backpressured; incomplete or
    // overwritten symbols invalidate the epoch rather than emitting older data.
    always @(posedge clk) begin
        if (rst) begin
            input_k<=0; sub_k<=0; seg<=11; started<=0; phase<=0;
            prelock_end<=0; count_before_lock<=0; tracking<=0;
            capture_full<=0; read_row<=0; write_row<=0; input_age<=0; bad<=0;
        end else begin
            if (begin_write) capture_full<=0;
            if (stage1_end) capture_full<=1;
            if (cv && !bad) begin
                if (sample[60:48] != input_k ||
                    (input_k==0 && (capture_full || busy_write)) ||
                    (started && sample[62:61] != (input_k==0 ? phase+2'd1 : phase)))
                    bad<=1;
                if (input_k==0) begin started<=1; phase<=sample[62:61]; end
                input_k<=input_k==5616 ? 13'd0 : input_k+13'd1;
                sub_k<=sub_k==431 || input_k==5616 ? 9'd0 : sub_k+9'd1;
                if (sub_k==431) begin
                    case (seg)
                        4'd1: seg<=0;
                        4'd0: seg<=2;
                        4'd12: seg<=11;
                        default: seg<=seg[0] ? seg-4'd2 : seg+4'd2;
                    endcase
                end
                if (input_k==5616 && count_before_lock<203)
                    count_before_lock<=count_before_lock+9'd1;
            end
            // Validated upstream marker precedes last-symbol k=0. Delay the
            // cursor initialization until the preceding symbol is committed.
            if (fv && !tracking && !bad) begin
                if (input_k!=0 || (started && phase!=2'd2)) bad<=1;
                else if (count_before_lock==203) prelock_end<=1;
            end
            if (take && finish_write) write_row<=next_row(write_row);
            // Last symbol has just been captured (stage1_end); the last
            // completed write denotes the preceding symbol start+202.
            if (prelock_end && stage1_end && !bad) begin
                tracking<=1; prelock_end<=0; read_row<=back(write_row,10'd203);
            end else if (start_emit) begin
                read_row<=next_row(read_row);
                if (input_age < 394) input_age<=input_age+10'd1;
            end
            if (tracking && (pending>=11'd570 ||
                (state==ADDRESS && !writing && input_age>=planned_delay &&
                 pending+{1'b0,planned_delay}>=11'd575)))
                bad<=1;
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            state<=IDLE; writing<=0; word_num<=0; group_num<=0; group_word<=0;
            mem_pos<=0; packing<=0; read_b<=0; cmd_addr<=0; cmd_len<=0; remaining<=0;
        end else case (state)
            IDLE: begin
                if (begin_write || begin_read) begin
                    writing<=begin_write; word_num<=0; group_num<=0; group_word<=0;
                    read_b<=0; mem_pos<=0; packing<=0; state<=PLAN;
                end
            end
            PLAN: begin
                planned_delay<=delay;
                state<=ADDRESS;
            end
            ADDRESS: begin
                // If the age guard rejects the row, never issue that request.
                if (bad || (!writing && input_age>=planned_delay &&
                    pending+{1'b0,planned_delay}>=11'd575)) state<=IDLE;
                else if (!writing && input_age<planned_delay) state<=ZERO;
                else begin
                    cmd_addr<={op_page,offset[11:0]}; state<=SIZE;
                end
            end
            SIZE: begin cmd_len<=4'(burst_size-5'd1); state<=COMMAND; end
            COMMAND: if (grant) begin remaining<=cmd_len; state<=XFER; end
            XFER, ZERO: if (take) begin
                if (writing) begin
                    word_num<=word_num+13'd1;
                    if (packing==2) begin packing<=0; mem_pos<=mem_pos+12'd1; end
                    else packing<=packing+2'd1;
                end else begin
                    if (read_b) begin
                        if (packing==2) begin packing<=0; mem_pos<=mem_pos+12'd1; end
                        else packing<=packing+2'd1;
                    end else mem_pos<=mem_pos+12'd1;
                    if (group_end) begin
                        group_num<=group_num==95 ? 7'd0 : group_num+7'd1;
                        group_word<=0;
                        if (group_num==95 && !read_b) begin read_b<=1; mem_pos<=0; end
                    end else group_word<=group_word+7'd1;
                end
                if (finish_read || finish_write) state<=IDLE;
                else if ((state==ZERO && group_end) || (state==XFER && remaining==0)) state<=PLAN;
                else if (state==XFER) remaining<=remaining-4'd1;
            end
            default: state<=IDLE;
        endcase
    end

    // Traverse restored data-segment order. Keep the independent bit-delay
    // branches per layer; suppress uninitialized history on each new epoch.
    reg emit_b, prefetched, reading;
    reg [6:0] emit_group;
    reg [5:0] emit_rank;
    reg [2:0] oct;
    reg [47:0] emit_carrier;
    reg [6:0] a_seen, b_seen;
    wire [11:0] out_pair = b_pair(emit_group,emit_rank[5:1]);
    wire [7:0] out_apair = {emit_group,emit_rank[1]};
    reg [31:0] out_aq;
    wire [31:0] out_lq,out_mq,out_hq;
    wire get_pair=emitting && !prefetched && !reading;
    st02_pair_store first_out(clk,{2{put_pair && packing==0}},mem_pos,out_pair,rd_value,get_pair,out_lq);
    st02_pair_store middle_out(clk,{2{put_pair && packing==1}},mem_pos,out_pair,rd_value,get_pair,out_mq);
    st02_pair_store last_out(clk,{2{put_pair && packing>=2}},mem_pos,out_pair,rd_value,get_pair,out_hq);
    wire load_carrier = emitting && reading && !bad;
    wire [47:0] b_input = emit_rank[0] ? {out_hq,out_mq[31:16]} : {out_mq[15:0],out_lq};
    wire [15:0] a_input = emit_rank[0] ? out_aq[31:16] : out_aq[15:0];
    wire [47:0] b_delayed;
    wire [15:0] a_delayed;
    assign a_delayed[15:8] = a_input[15:8];
    for (genvar b=0; b<6; b=b+1) begin : branch
        localparam integer D = 120 - 24*b;
        if (D == 0) assign b_delayed[8*b +: 8] = b_input[8*b +: 8];
        else begin
            (* shreg_extract="yes" *) reg [D-1:0] shift [0:7];
            for (genvar j=0; j<8; j=j+1) begin : bitline
                always @(posedge clk) if (load_carrier && emit_b)
                    shift[j] <= {shift[j][D-2:0],b_input[8*b+j]};
                assign b_delayed[8*b+j] = b_seen >= 7'(D) && shift[j][D-1];
            end
        end
    end
    for (genvar j=0; j<8; j=j+1) begin : a_bitline
        (* shreg_extract="yes" *) reg [119:0] shift;
        always @(posedge clk) if (load_carrier && !emit_b) shift <= {shift[118:0],a_input[j]};
        assign a_delayed[j] = a_seen==120 && shift[119];
    end
    always @(posedge clk) begin
        if (emitting && !prefetched && !reading) begin
            out_aq<=out_a[out_apair];
        end
    end
    assign iv = prefetched && !bad && !rst;
    assign layer_b = emit_b;
    assign llr = emit_carrier[8*oct +: 8];
    always @(posedge clk) begin
        if (rst) begin
            emitting<=0; emit_b<=0; prefetched<=0; reading<=0;
            emit_group<=0; emit_rank<=0; oct<=0; a_seen<=0; b_seen<=0;
        end else if (start_emit && !bad) begin
            emitting<=1; emit_b<=0; prefetched<=0; reading<=0;
            emit_group<=0; emit_rank<=0; oct<=0;
        end else if (emitting && !bad) begin
            if (load_carrier) begin
                emit_carrier<=emit_b ? b_delayed : {32'd0,a_delayed};
                prefetched<=1; reading<=0; oct<=0;
                if (emit_b && b_seen!=120) b_seen<=b_seen+7'd1;
                if (!emit_b && a_seen!=120) a_seen<=a_seen+7'd1;
            end else if (!prefetched) reading<=1;
            else if (iv && ready) begin
                if (oct == (emit_b ? 3'd5 : 3'd1)) begin
                    prefetched<=0;
                    if (emit_group==95) begin
                        emit_group<=0;
                        if (emit_rank==(emit_b ? 6'd47 : 6'd3)) begin
                            emit_rank<=0; emit_b<=1;
                            if (emit_b) emitting<=0;
                        end else emit_rank<=emit_rank+6'd1;
                    end else emit_group<=emit_group+7'd1;
                end else oct<=oct+3'd1;
            end
        end
    end
endmodule
