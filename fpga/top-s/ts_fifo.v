// 128 committed packets. Non-stallable input, ready/valid output.
// Each output record is 47 payload words, zero-extended tag, source sequence.
// Filter configuration is sampled at the first valid word, not at commit.
module ts_fifo (
    input wire clk, reset, abort_packet,
    input wire [16:0] filter_cfg,
    input wire valid, last,
    input wire [31:0] data,
    input wire [22:0] tag,
    output wire [31:0] m_data,
    output wire m_valid,
    input wire m_ready,
    output reg [31:0] accepted, filtered, dropped, malformed, peak,
    output wire [31:0] level
);
    // Dense 47-word slots: 6016 words rather than 128*64 payload words.
    (* ram_style="block" *) reg [31:0] payload [0:6015];
    (* ram_style="block" *) reg [54:0] metadata [0:127];
    reg [12:0] write_base, read_base;
    reg [6:0] write_slot, read_slot;
    reg [7:0] used;
    reg [5:0] in_pos, out_pos;
    reg [22:0] first_tag;
    reg rejected, blocked, selected;
    reg [31:0] source_seq;
    reg out_valid;
    reg [31:0] read_payload;
    reg [54:0] read_metadata;

    wire choose = in_pos==0 ? (!filter_cfg[16] || filter_cfg[15:0]==tag[15:0]) : selected;
    wire no_space = in_pos==0 ? used==128 : blocked;
    wire corrupt = in_pos==0 ? data[7:0]!=8'h47 : rejected || first_tag!=tag;
    wire commit = valid && last && in_pos==46 && !corrupt && choose && !no_space && !reset && !abort_packet;
    wire pop = out_valid && m_ready && out_pos==48 && !reset;
    wire [12:0] next_read_base = read_slot==127 ? 13'd0 : read_base+13'd47;
    wire [6:0] next_read_slot = read_slot+7'd1;
    wire advance = out_valid && m_ready;
    wire fetch = !reset && ((!out_valid && used!=0) ||
                 (advance && (out_pos!=48 || used>1)));
    wire [5:0] fetch_pos = !out_valid || out_pos==48 ? 6'd0 : out_pos+6'd1;
    wire [12:0] fetch_base = advance && out_pos==48 ? next_read_base : read_base;
    wire [6:0] fetch_slot = advance && out_pos==48 ? next_read_slot : read_slot;
    wire [12:0] read_address = fetch_base + (fetch_pos<47 ? {7'd0,fetch_pos} : 13'd0);

    assign level = {24'd0,used};
    assign m_valid = out_valid;
    assign m_data = out_pos<47 ? read_payload :
                    out_pos==47 ? {9'd0,read_metadata[22:0]} : read_metadata[54:23];

    // No reset on RAM or RAM data registers; validity excludes stale contents.
    always @(posedge clk) begin
        if(valid && !reset && !abort_packet && choose && !no_space && in_pos<47)
            payload[write_base+{7'd0,in_pos}] <= data;
        if(commit) metadata[write_slot] <= {source_seq,tag};
        if(fetch) begin
            read_payload <= payload[read_address];
            read_metadata <= metadata[fetch_slot];
        end
    end

    always @(posedge clk) begin
        if(reset) begin
            write_base<=0;read_base<=0;write_slot<=0;read_slot<=0;
            used<=0;in_pos<=0;out_pos<=0;out_valid<=0;
            first_tag<=0;rejected<=0;blocked<=0;selected<=0;source_seq<=0;
            accepted<=0;filtered<=0;dropped<=0;malformed<=0;peak<=0;
        end else begin
            case({commit,pop})
                2'b10: used<=used+1'b1;
                2'b01: used<=used-1'b1;
                default: ;
            endcase
            if(commit && !pop && {24'd0,used}>=peak) peak<={24'd0,used}+32'd1;
            if(fetch) begin out_valid<=1;out_pos<=fetch_pos;end
            else if(advance) begin out_valid<=0;out_pos<=0;end
            if(pop) begin read_base<=next_read_base;read_slot<=next_read_slot;end
            if(abort_packet) begin
                in_pos<=0;first_tag<=0;rejected<=0;blocked<=0;selected<=0;
            end else if(valid) begin
                if(in_pos==0) begin
                    first_tag<=tag;blocked<=used==128;selected<=choose;
                end
                rejected<=corrupt;
                if(last) begin
                    in_pos<=0;
                    source_seq<=source_seq+32'd1;
                    if(corrupt || in_pos!=46) malformed<=malformed+32'd1;
                    else if(!choose) filtered<=filtered+32'd1;
                    else if(no_space) dropped<=dropped+32'd1;
                    else begin
                        accepted<=accepted+32'd1;
                        write_base<=write_slot==127 ? 13'd0 : write_base+13'd47;
                        write_slot<=write_slot+7'd1;
                    end
                end else if(in_pos<47) in_pos<=in_pos+6'd1;
            end
        end
    end
endmodule
