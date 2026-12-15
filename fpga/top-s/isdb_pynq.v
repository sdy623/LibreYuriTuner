// Static receive-only boundary. One profile per bitstream. ADC never stalls.
// S_AXI is the decoder clock. Dedicated write-only DMA; no IIO ownership changes.
module isdb_pynq #(parameter integer IS_S=1, parameter integer STREAM_VERSION=2,
    parameter integer ENABLE_AUTO_CFO=0) (
    (* X_INTERFACE_INFO="xilinx.com:signal:clock:1.0 s_axi_aclk CLK", X_INTERFACE_PARAMETER="ASSOCIATED_BUSIF s_axi:m_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 80000000" *)
    input wire s_axi_aclk,
    (* X_INTERFACE_INFO="xilinx.com:signal:reset:1.0 s_axi_aresetn RST", X_INTERFACE_PARAMETER="POLARITY ACTIVE_LOW" *)
    input wire s_axi_aresetn,
    input wire [11:0] s_axi_awaddr, input wire [2:0] s_axi_awprot,
    input wire s_axi_awvalid, output wire s_axi_awready,
    input wire [31:0] s_axi_wdata, input wire [3:0] s_axi_wstrb,
    input wire s_axi_wvalid, output wire s_axi_wready,
    output reg [1:0] s_axi_bresp, output reg s_axi_bvalid, input wire s_axi_bready,
    input wire [11:0] s_axi_araddr, input wire [2:0] s_axi_arprot,
    input wire s_axi_arvalid, output wire s_axi_arready,
    output reg [31:0] s_axi_rdata, output reg [1:0] s_axi_rresp,
    output reg s_axi_rvalid, input wire s_axi_rready,
    (* X_INTERFACE_INFO="xilinx.com:signal:clock:1.0 adc_clk CLK", X_INTERFACE_PARAMETER="ASSOCIATED_RESET adc_rst" *)
    input wire adc_clk,
    (* X_INTERFACE_INFO="xilinx.com:signal:reset:1.0 adc_rst RST", X_INTERFACE_PARAMETER="POLARITY ACTIVE_HIGH" *)
    input wire adc_rst,
    (* X_INTERFACE_INFO="xilinx.com:interface:aximm:1.0 m_axi AWADDR", X_INTERFACE_PARAMETER="PROTOCOL AXI4, ADDR_WIDTH 32, DATA_WIDTH 32, READ_WRITE_MODE WRITE_ONLY, MAX_BURST_LENGTH 16, NUM_WRITE_OUTSTANDING 1" *)
    output wire [31:0] m_axi_awaddr,
    output wire [7:0] m_axi_awlen, output wire [2:0] m_axi_awsize,
    output wire [1:0] m_axi_awburst, output wire m_axi_awvalid, input wire m_axi_awready,
    output wire [31:0] m_axi_wdata, output wire [3:0] m_axi_wstrb,
    output wire m_axi_wlast, m_axi_wvalid, input wire m_axi_wready,
    input wire [1:0] m_axi_bresp, input wire m_axi_bvalid, output wire m_axi_bready,
    input wire sample_valid,
    input wire signed [15:0] sample_i, sample_q
);
    wire clk=s_axi_aclk, reset=~s_axi_aresetn;
    reg run;
    // Cross the run level into the sampling clock. Keep the core reset
    // during external ADC reset. Both clocks must be active during stop/start.
    (* ASYNC_REG="TRUE", SHREG_EXTRACT="NO" *) reg [1:0] run_adc=0, online_sync=0;
    (* ASYNC_REG="TRUE", SHREG_EXTRACT="NO" *) reg [1:0] adc_reset_sync=3;
    wire online;
    // Launch both CDC signals from a single source flop, never an ADC-domain
    // combinatorial cone feeding the asynchronous FIFO preset or status sync.
    (* DONT_TOUCH="TRUE" *) reg sample_reset=1, online_adc=0;
    always @(posedge adc_clk) begin
        sample_reset <= adc_rst || !run_adc[1];
        online_adc <= !sample_reset && online;
    end
    always @(posedge adc_clk)
        if (adc_rst) run_adc<=0;
        else run_adc<={run_adc[0],run};
    always @(posedge clk) begin
        adc_reset_sync<={adc_reset_sync[0],adc_rst};
        online_sync<={online_sync[0],online_adc};
    end
    wire [44:0] monitor;
    wire core_reset=reset || !run || adc_reset_sync[1];
    wire locked;
    wire [31:0] errors,adc_losses,tmcc_errors,rs_bad,packets;
    wire [31:0] td;
    wire [22:0] tu;
    wire tv,tl,frame;
    wire [203:0] bits;
    wire [31:0] ts_drops,ts_errors,rx_overruns,adc_restarts;
    wire corrected_valid, cfo_ready, cfo_cut;
    wire signed [15:0] corrected_i, corrected_q;
    wire signed [31:0] cfo_frequency_step;
    wire [31:0] cfo_training_samples;
    generate if (ENABLE_AUTO_CFO != 0) begin : cfo_enabled
        wire shifted_valid, use_correction;
        wire signed [15:0] shifted_i, shifted_q;
        reg was_correcting;
        always @(posedge adc_clk)
            if(sample_reset) was_correcting<=1'b0;
            else was_correcting<=use_correction;
        // A rejected estimate leaves the original receive path bit- and
        // cycle-identical. A nonzero correction starts a clean receive epoch.
        assign cfo_cut=use_correction && !was_correcting;
        assign corrected_valid=use_correction ? shifted_valid : sample_valid;
        assign corrected_i=use_correction ? shifted_i : sample_i;
        assign corrected_q=use_correction ? shifted_q : sample_q;
        b2_coarse_cfo cfo(.clk(adc_clk),.rst(sample_reset),.iv(sample_valid),
            .i(sample_i),.q(sample_q),.ov(shifted_valid),.oi(shifted_i),.oq(shifted_q),
            .ready(cfo_ready),.correction_active(use_correction),
            .frequency_step(cfo_frequency_step),.training_samples(cfo_training_samples));
    end else begin : cfo_bypassed
        assign corrected_valid=sample_valid;
        assign corrected_i=sample_i;
        assign corrected_q=sample_q;
        assign cfo_ready=1'b0;
        assign cfo_cut=1'b0;
        assign cfo_frequency_step=32'sd0;
        assign cfo_training_samples=32'd0;
    end endgenerate
    generate if (IS_S != 0) begin : satellite
        isdb_s_rx rx(.monitor(monitor),.clk(clk),.rst(core_reset),.adc_clk(adc_clk),.adc_rst(sample_reset),
            .sample_valid(corrected_valid),.sample_i(corrected_i),.sample_q(corrected_q),
            .sample_expected(corrected_valid),.sample_discontinuity(cfo_cut),.sample_online(online),
            .locked(locked),.errors(errors),.adc_losses(adc_losses),.tmcc_errors(tmcc_errors),
            .ts_drops(ts_drops),.ts_errors(ts_errors),.rx_overruns(rx_overruns),.adc_restarts(adc_restarts),
            .rs_bad(rs_bad),.packets(packets),.tdata(td),.tuser(tu),.tvalid(tv),.tlast(tl),.tready(1'b1));
        assign frame=0;
        assign bits=0;
    end else begin : unsupported
        initial $error("Only ISDB-S is supported by this stream design");
    end endgenerate

    // AXI4-Lite: latch address and data independently, one outstanding
    // transaction per direction. Responses are stable until consumed.
    reg have_a,have_d;
    reg [11:0] addr;
    reg [31:0] data;
    reg [3:0] strobes;
    assign s_axi_awready=!have_a && !s_axi_bvalid && !reset;
    assign s_axi_wready=!have_d && !s_axi_bvalid && !reset;
    reg [31:0] epoch;
    reg was_reset;
    assign s_axi_arready=!s_axi_rvalid && !reset;
    always @(posedge clk) begin
        was_reset<=core_reset;
        if(reset) epoch<=0;
        else if(was_reset && !core_reset) epoch<=epoch+1;
    end
    wire write=have_a && have_d;
    wire [31:0] head,dropped,malformed,peak,level,accepted,filtered,stream_word;
    reg [31:0] tail,base;
    reg [16:0] filter_cfg;
    reg enable;
    wire busy,fault,stream_valid,stream_ready;
    wire idle=!enable && !busy && !run;
    wire clear=write && addr==12'h204 && strobes==15 && data==2 && idle;
    // RX reset can interrupt the producer. Never retract a committed word or
    // abandon an AXI burst: only an explicit, quiescent clear resets this path.
    ts_fifo fifo(.clk(clk),.reset(reset || clear),.abort_packet(core_reset),
        .filter_cfg(filter_cfg),.valid(tv && !core_reset),.last(tl),.data(td),.tag(tu),
        .m_data(stream_word),.m_valid(stream_valid),.m_ready(stream_ready),
        .accepted(accepted),.filtered(filtered),.dropped(dropped),
        .malformed(malformed),.peak(peak),.level(level));
    ts_dma dma(.clk(clk),.reset(reset),.enable(enable),.clear(clear),
        .base(base),.tail(tail),.head(head),.busy(busy),.fault(fault),
        .s_data(stream_word),.s_valid(stream_valid),.s_ready(stream_ready),
        .m_axi_awaddr(m_axi_awaddr),.m_axi_awlen(m_axi_awlen),.m_axi_awsize(m_axi_awsize),
        .m_axi_awburst(m_axi_awburst),.m_axi_awvalid(m_axi_awvalid),.m_axi_awready(m_axi_awready),
        .m_axi_wdata(m_axi_wdata),.m_axi_wstrb(m_axi_wstrb),.m_axi_wlast(m_axi_wlast),
        .m_axi_wvalid(m_axi_wvalid),.m_axi_wready(m_axi_wready),
        .m_axi_bresp(m_axi_bresp),.m_axi_bvalid(m_axi_bvalid),.m_axi_bready(m_axi_bready));
    // SYM1: same 80 MHz clock as S_AXI. Register the passive fork so RAM
    // address/data timing is independent of the carrier correction pipeline.
    reg [44:0] sym_pipe;
    reg [9:0] sym_index;
    wire sym_busy, sym_frozen;
    wire [42:0] sym_word;
    wire [31:0] sym_epoch, sym_rejected, sym_cancelled;
    wire sym_cmd=write && addr==12'h304 && strobes==15;
    wire sym_release=sym_cmd && data==2;
    wire sym_cut=core_reset || !locked || sym_pipe[44];
    wire sym_ready=sym_frozen && !sym_cut && sym_epoch==epoch;
    always @(posedge clk) begin
        sym_pipe<=core_reset ? 45'd0 : monitor;
        if(core_reset) sym_index<=0;
        else if(write && addr==12'h308 && strobes==15 && data<=1023)
            sym_index<=data[9:0];
    end
    symbol_tap symbols(
        .clk(clk),.reset(core_reset),.arm(sym_cmd && data==1),
        .release_bank(sym_release || sym_cut),.locked(locked),
        .abort_capture(sym_pipe[44] || sym_release),.epoch(epoch),
        .mv(sym_pipe[43]),.take(1'b1),.mi(sym_pipe[11:0]),.mq(sym_pipe[23:12]),
        .mf(sym_pipe[42:40]),.mp(sym_pipe[39:24]),.read_index(sym_index),
        .sample(sym_word),.busy(sym_busy),.frozen(sym_frozen),
        .captured_epoch(sym_epoch),.rejected(sym_rejected),.cancelled(sym_cancelled));

    wire cmd=write && addr==12'h018 && strobes[0];
    wire arm=cmd && data[7:0]==1 && run;
    wire cancel=cmd && data[7:0]==2;
    always @(posedge clk) begin
        if (reset) begin
            have_a<=0; have_d<=0; s_axi_bvalid<=0; s_axi_bresp<=0; run<=0;
            tail<=0; base<=0; enable<=0; filter_cfg<=0;
        end else begin
            if (s_axi_awready && s_axi_awvalid) begin addr<=s_axi_awaddr; have_a<=1; end
            if (s_axi_wready && s_axi_wvalid) begin
                data<=s_axi_wdata; strobes<=s_axi_wstrb; have_d<=1;
            end
            if (s_axi_bready) s_axi_bvalid<=0;
            if (write) begin
                have_a<=0; have_d<=0; s_axi_bvalid<=1; s_axi_bresp<=0;
                case(addr)
                    12'h304: if(strobes!=15 || (data!=1 && data!=2)) s_axi_bresp<=2;
                    12'h308: if(strobes!=15 || data>1023) s_axi_bresp<=2;
                    12'h010: if(strobes[0]) run<=data[0];
                    12'h018: if(strobes[0] && !arm && !cancel) s_axi_bresp<=2;
                    12'h080: if(strobes[0] && data[7:0]!=1) s_axi_bresp<=2;
                    12'h04c: if(strobes!=0) begin
                        if(strobes==15 && (data-tail)<=(head-tail)) tail<=data;
                        else s_axi_bresp<=2;
                    end
                    12'h06c: if(strobes!=0) begin
                        if(strobes==15 && data[31:17]==0) filter_cfg<=data[16:0];
                        else s_axi_bresp<=2;
                    end
                    12'h200: if(strobes!=0) begin
                        if(strobes==15 && idle && head==0 && tail==0 && data[11:0]==0 &&
                           data>=32'h00100000 && data<=32'h3f9e0000) base<=data;
                        else s_axi_bresp<=2;
                    end
                    12'h204: if(strobes!=0) begin
                        if(strobes!=15) s_axi_bresp<=2;
                        else if(data==0) enable<=0;
                        else if(data==1 && base!=0 && !fault) enable<=1;
                        else if(clear) begin tail<=0; base<=0; end
                        else s_axi_bresp<=2;
                    end
                    default: s_axi_bresp<=2;
                endcase
            end
        end
    end

    // The snapshot is readable only after a complete TS packet or TMCC.
    // Arming mid-packet discards the suffix without changing RX flow.
    reg armed,ready,failed,copying;
    reg [31:0] generation;
    reg [22:0] tag;
    reg [5:0] beat;
    reg [31:0] words[0:46];
    reg [203:0] snapshot;
    always @(posedge clk) begin
        if (reset) generation<=0;
        if (core_reset || cancel || arm) begin
            armed<=arm && !core_reset; ready<=0; failed<=0; copying<=0;
            tag<=0;
        end else if (armed) begin
            if (IS_S != 0 && tv && (copying || beat==0)) begin
                if (tl!=(beat==46) || (copying && tag!=tu) || (beat==0 && td[7:0]!=8'h47)) begin
                    armed<=0; failed<=1; copying<=0;
                end else begin
                    if (beat==0) tag<=tu;
                    words[beat]<=td;
                    copying<=!tl;
                    if (tl) begin
                        generation<=generation+1; armed<=0; ready<=1;
                    end
                end
            end else if (IS_S==0 && frame) begin
                snapshot<=bits; generation<=generation+1; armed<=0; ready<=1;
            end
        end
        if (core_reset) beat<=0;
        else if (tv) beat<=tl ? 0 : (beat<47 ? beat+1'b1 : 6'd47);
    end
    // One clock-edge cut across all decoder-domain counters. Reading this
    // bank never releases slots, clears counters, or touches the single shot.
    wire [31:0] flags={27'd0,failed,ready,armed,locked && !core_reset,online_sync[1] && !core_reset};
    reg [31:0] cycles,debug_gen;
    reg debug_valid;
    reg [31:0] debug_bank[0:19];
    always @(posedge clk) begin
        cycles<=core_reset ? 32'd0 : cycles+1;
        if(reset) begin debug_gen<=0; debug_valid<=0; end
        else if(write && addr==12'h080 && strobes[0] && data[7:0]==1) begin
            debug_gen<=debug_gen+1; debug_valid<=1;
            debug_bank[0]<=epoch;
            debug_bank[1]<=flags;
            debug_bank[2]<=adc_losses;
            debug_bank[3]<=errors;
            debug_bank[4]<=tmcc_errors;
            debug_bank[5]<=rs_bad;
            debug_bank[6]<=packets;
            debug_bank[7]<=head;
            debug_bank[8]<=tail;
            debug_bank[9]<=dropped;
            debug_bank[10]<=malformed;
            debug_bank[11]<=peak;
            debug_bank[12]<=level;
            debug_bank[13]<=accepted;
            debug_bank[14]<=filtered;
            debug_bank[15]<=ts_drops;
            debug_bank[16]<=ts_errors;
            debug_bank[17]<=rx_overruns;
            debug_bank[18]<=adc_restarts;
            debug_bank[19]<=cycles;
        end
    end
    wire [223:0] padded={20'd0,snapshot};
    wire [5:0] index=s_axi_araddr[7:2];
    always @(posedge clk) begin
        if (reset) begin
            s_axi_rvalid<=0; s_axi_rdata<=0; s_axi_rresp<=0;
        end else if (s_axi_arready && s_axi_arvalid) begin
            s_axi_rvalid<=1; s_axi_rresp<=0; s_axi_rdata<=0;
            case(s_axi_araddr)
                12'h300: s_axi_rdata<=32'h53594d31; // SYM1
                12'h304: s_axi_rdata<={30'd0,sym_ready,sym_busy};
                12'h308: s_axi_rdata<={22'd0,sym_index};
                12'h30c: s_axi_rdata<=sym_ready ? {8'd0,sym_word[23:0]} : 0;
                12'h310: s_axi_rdata<=sym_ready ? {13'd0,sym_word[42:24]} : 0;
                12'h314: s_axi_rdata<=sym_epoch;
                12'h318: s_axi_rdata<=sym_rejected;
                12'h31c: s_axi_rdata<=sym_cancelled;
                12'h000: s_axi_rdata<=32'h49534442;
                12'h004: s_axi_rdata<=32'h00010000;
                12'h008: s_axi_rdata<=IS_S!=0 ? 1 : 2;
                12'h00c: s_axi_rdata<=IS_S!=0 ? 40000000 : 8126983;
                12'h010: s_axi_rdata<={31'd0,run};
                12'h014: s_axi_rdata<=flags;
                12'h01c: s_axi_rdata<=generation;
                12'h020: s_axi_rdata<=errors;
                12'h024: s_axi_rdata<=adc_losses;
                12'h028: s_axi_rdata<=tmcc_errors;
                12'h02c: s_axi_rdata<=rs_bad;
                12'h030: s_axi_rdata<=packets;
                12'h034: s_axi_rdata<={9'd0,tag};
                12'h040: s_axi_rdata<=32'h54535230 + STREAM_VERSION;
                12'h044: s_axi_rdata<=32768;
                12'h048: s_axi_rdata<=head;
                12'h04c: s_axi_rdata<=tail;
                12'h050: s_axi_rdata<=dropped;
                12'h054: s_axi_rdata<=malformed;
                12'h058: s_axi_rdata<=peak;
                12'h05c: s_axi_rdata<=level;
                12'h060: s_axi_rdata<=epoch;
                12'h064: s_axi_rdata<=accepted;
                12'h068: s_axi_rdata<=filtered;
                12'h06c: s_axi_rdata<={15'd0,filter_cfg};
                12'h200: s_axi_rdata<=base;
                12'h204: s_axi_rdata<={29'd0,fault,busy,enable};
                12'h070: s_axi_rdata<=ts_drops;
                12'h074: s_axi_rdata<=ts_errors;
                12'h078: s_axi_rdata<=rx_overruns;
                12'h07c: s_axi_rdata<=adc_restarts;
                12'h080: s_axi_rdata<=debug_gen;
                default: if(s_axi_araddr>=12'h084 && s_axi_araddr<=12'h0d0 && s_axi_araddr[1:0]==0)
                    s_axi_rdata<=!debug_valid ? 0 : debug_bank[s_axi_araddr[6:2]-5'd1];
                else if(s_axi_araddr[11:8]==1 && s_axi_araddr[1:0]==0 &&
                            index < (IS_S!=0 ? 47 : 7)) begin
                    if (ready) s_axi_rdata<= IS_S!=0 ? words[index] : padded[index[2:0]*32+:32];
                end else s_axi_rresp<=2;
            endcase
        end else if (s_axi_rready) s_axi_rvalid<=0;
    end
endmodule
