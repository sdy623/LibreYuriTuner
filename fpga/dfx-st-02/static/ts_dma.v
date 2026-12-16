// 49-word records -> 32768-record DDR ring. One outstanding AXI write burst.
// Global reset must also reset the AXI fabric. Clear is accepted only when idle.
// Hold base stable between clear operations; tail is validated by the owner.
module ts_dma (
    input wire clk, reset, enable, clear,
    input wire [31:0] base, tail,
    output reg [31:0] head,
    output wire busy,
    output reg fault,
    input wire [31:0] s_data,
    input wire s_valid,
    output wire s_ready,
    output reg [31:0] m_axi_awaddr,
    output reg [7:0] m_axi_awlen,
    output wire [2:0] m_axi_awsize,
    output wire [1:0] m_axi_awburst,
    output reg m_axi_awvalid,
    input wire m_axi_awready,
    output wire [31:0] m_axi_wdata,
    output wire [3:0] m_axi_wstrb,
    output wire m_axi_wlast, m_axi_wvalid,
    input wire m_axi_wready,
    input wire [1:0] m_axi_bresp,
    input wire m_axi_bvalid,
    output wire m_axi_bready
);
    localparam IDLE=3'd0, PLAN=3'd1, WRITE=3'd2, RESPONSE=3'd3;
    reg [2:0] state;
    // 32768 * 196 = 0x620000 bytes. This offset advances only on publication.
    reg [22:0] record_offset;
    reg [31:0] burst_address;
    reg [5:0] remaining;
    reg [4:0] burst_words, words_left;
    wire [31:0] used = head-tail;
    wire base_valid = base[11:0]==0 && base<=32'h3f9e0000;
    wire [10:0] page_words = 11'd1024-{1'b0,burst_address[11:2]};
    wire [4:0] limit_words = remaining>6'd16 ? 5'd16 : remaining[4:0];
    wire [4:0] next_words = page_words<{6'd0,limit_words} ? page_words[4:0] : limit_words;
    assign busy = state!=IDLE;
    assign m_axi_awsize = 3'd2;
    assign m_axi_awburst = 2'b01;
    assign m_axi_wstrb = 4'hf;
    assign m_axi_wdata = s_data;
    assign m_axi_wvalid = state==WRITE && words_left!=0 && s_valid;
    assign m_axi_wlast = words_left==1;
    assign s_ready = state==WRITE && words_left!=0 && m_axi_wready;
    assign m_axi_bready = state==RESPONSE;

    always @(posedge clk) begin
        if (reset) begin
            state<=IDLE; head<=0; fault<=0; record_offset<=0;
            m_axi_awaddr<=0; m_axi_awlen<=0; m_axi_awvalid<=0;
            burst_address<=0; remaining<=0; burst_words<=0; words_left<=0;
        end else begin
            case(state)
                IDLE: begin
                    if(clear) begin
                        head<=0; record_offset<=0; fault<=0;
                    end else if(enable && !fault && s_valid && used<32'd32768) begin
                        if(!base_valid) fault<=1;
                        else begin
                            burst_address<=base+{9'd0,record_offset};
                            remaining<=49;
                            state<=PLAN;
                        end
                    end
                end
                PLAN: begin
                    m_axi_awaddr<=burst_address;
                    m_axi_awlen<={3'd0,next_words}-8'd1;
                    m_axi_awvalid<=1;
                    burst_words<=next_words; words_left<=next_words;
                    state<=WRITE;
                end
                WRITE: begin
                    // W may complete before AW. Neither channel waits for the other.
                    if(m_axi_awvalid && m_axi_awready) m_axi_awvalid<=0;
                    if(m_axi_wvalid && m_axi_wready) words_left<=words_left-1'b1;
                    if(!m_axi_awvalid && words_left==0) state<=RESPONSE;
                end
                RESPONSE: if(m_axi_bvalid) begin
                    if(m_axi_bresp!=2'b00) begin
                        // Partial DDR record stays unpublished. Recovery also flushes
                        // the upstream FIFO before clear/re-enable, by the owner.
                        fault<=1; state<=IDLE;
                    end else if(remaining=={1'b0,burst_words}) begin
                        head<=head+1;
                        record_offset<=head[14:0]==15'h7fff ? 23'd0 : record_offset+23'd196;
                        state<=IDLE;
                    end else begin
                        remaining<=remaining-{1'b0,burst_words};
                        burst_address<=burst_address+{25'd0,burst_words,2'b00};
                        state<=PLAN;
                    end
                end
                default: begin state<=IDLE; fault<=1; m_axi_awvalid<=0; end
            endcase
        end
    end
endmodule
