// Ring DMA owns a complete AW/W/B transaction, including W-before-AW.
// Scratch data is collected BEFORE AW; RX stop can cancel only that collection.
// An issued scratch transaction is always drained, independent of RUN and ENABLE.
module st02_hp(
    input wire clk,reset,clear,active,input wire [31:0] base,
    input wire req,wr,input wire [23:0] addr,input wire [3:0] len,
    output wire grant,input wire wvalid,input wire [31:0] wdata,output wire wready,
    output wire rvalid,output wire [31:0] rdata,output wire busy,output reg fault,
    input wire [31:0] ring_awaddr,input wire [7:0] ring_awlen,
    input wire ring_awvalid,output wire ring_awready,
    input wire [31:0] ring_wdata,input wire ring_wlast,ring_wvalid,output wire ring_wready,
    output wire [1:0] ring_bresp,output wire ring_bvalid,input wire ring_bready,
    output wire [31:0] m_axi_awaddr,output wire [7:0] m_axi_awlen,
    output wire [2:0] m_axi_awsize,output wire [1:0] m_axi_awburst,
    output wire m_axi_awvalid,input wire m_axi_awready,
    output wire [31:0] m_axi_wdata,output wire [3:0] m_axi_wstrb,
    output wire m_axi_wlast,m_axi_wvalid,input wire m_axi_wready,
    input wire [1:0] m_axi_bresp,input wire m_axi_bvalid,output wire m_axi_bready,
    output wire [31:0] m_axi_araddr,output wire [7:0] m_axi_arlen,
    output wire [2:0] m_axi_arsize,output wire [1:0] m_axi_arburst,
    output wire m_axi_arvalid,input wire m_axi_arready,
    input wire [31:0] m_axi_rdata,input wire [1:0] m_axi_rresp,
    input wire m_axi_rlast,m_axi_rvalid,output wire m_axi_rready
);
    localparam FREE=0,COLLECT=1,SEND=2,RESP=3,AR=4,READ=5;
    reg [2:0] state;
    reg [31:0] dest;
    reg [3:0] last,beat;
    reg aw_pending,w_pending,ring_live;
    (* ram_style="distributed" *) reg [31:0] buffer [0:15];
    wire owner=state==COLLECT || state==SEND || state==RESP;
    wire ring_req=ring_awvalid || ring_wvalid;
    wire [10:0] page_end={1'b0,addr[11:2]}+{7'd0,len};
    wire legal=addr[1:0]==0 && !page_end[10] && base[11:0]==0 &&
               base>=32'h00100000 && base<=32'h3e9e0000;
    assign busy=state!=FREE;
    assign grant=!busy && !fault && active && req && (!wr || (!ring_live && !ring_req));
    assign wready=state==COLLECT && active;
    assign rvalid=state==READ && m_axi_rvalid && active && !fault && !m_axi_rresp &&
                  (m_axi_rlast==(beat==last));
    assign rdata=m_axi_rdata;
    assign m_axi_arsize=2;
    assign m_axi_arburst=1;
    assign m_axi_araddr=dest;
    assign m_axi_arlen={4'b0,last};
    assign m_axi_arvalid=state==AR;
    assign m_axi_rready=state==READ;
    assign m_axi_awsize=2;
    assign m_axi_awburst=1;
    assign m_axi_wstrb=15;
    assign m_axi_awvalid=owner ? (state==SEND && aw_pending) : ring_awvalid;
    assign m_axi_awaddr=owner ? dest : ring_awaddr;
    assign m_axi_awlen=owner ? {4'd0,last} : ring_awlen;
    assign m_axi_wvalid=owner ? (state==SEND && w_pending) : ring_wvalid;
    assign m_axi_wdata=owner ? buffer[beat] : ring_wdata;
    assign m_axi_wlast=owner ? beat==last : ring_wlast;
    assign m_axi_bready=owner ? state==RESP : ring_bready;
    assign ring_awready=!owner && m_axi_awready;
    assign ring_wready=!owner && m_axi_wready;
    assign ring_bvalid=!owner && m_axi_bvalid;
    assign ring_bresp=m_axi_bresp;
    always @(posedge clk) begin
        if(wvalid && wready) buffer[beat]<=wdata;
        if(reset || clear) begin
            state<=FREE;ring_live<=0;fault<=0;aw_pending<=0;w_pending<=0;
            dest<=0;beat<=0;last<=0;
        end else begin
            if(!owner && ring_req) ring_live<=1;
            if(ring_bvalid && ring_bready) ring_live<=0;
            case(state)
                FREE: if(grant) begin
                    if(!legal) fault<=1;
                    else begin
                        dest<=base+32'h620000+{8'd0,addr};
                        last<=len;beat<=0;state<=wr ? COLLECT : AR;
                    end
                end
                COLLECT: if(!active) state<=FREE;
                    else if(wvalid) begin
                        if(beat==last) begin
                            state<=SEND;beat<=0;aw_pending<=1;w_pending<=1;
                        end else beat<=beat+1'b1;
                    end
                SEND: begin
                    if(m_axi_awready) aw_pending<=0;
                    if(w_pending && m_axi_wready) begin
                        if(beat==last) w_pending<=0;
                        else beat<=beat+1'b1;
                    end
                    if(!aw_pending && !w_pending) state<=RESP;
                end
                RESP: if(m_axi_bvalid) begin
                    if(m_axi_bresp!=0) fault<=1;
                    state<=FREE;
                end
                AR: if(m_axi_arready) state<=READ;
                READ: if(m_axi_rvalid) begin
                    if(m_axi_rresp!=0 || m_axi_rlast!=(beat==last)) fault<=1;
                    if(m_axi_rlast) state<=FREE;
                    else beat<=beat+1'b1;
                end
                default: begin fault<=1;state<=FREE;end
            endcase
        end
    end
endmodule
