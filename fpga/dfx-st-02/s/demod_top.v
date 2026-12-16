module demod_top (
    input wire clk, core_reset, adc_clk, sample_reset, sample_valid,
    input wire signed [15:0] sample_i, sample_q,
    input wire [10:0] backend,
    output wire [1:0] kind,
    output wire online, locked, valid,
    output wire [100:0] payload,
    output wire [287:0] status
);

    localparam ENABLE_AUTO_CFO=1;
    wire [44:0] monitor;
    wire [31:0] errors,adc_losses,tmcc_errors,rs_bad,packets,td,
                ts_drops,ts_errors,rx_overruns,adc_restarts;
    wire [22:0] tu;
    wire tv,tl;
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
    generate begin : satellite
        isdb_s_rx rx(.monitor(monitor),.clk(clk),.rst(core_reset),.adc_clk(adc_clk),.adc_rst(sample_reset),
            .sample_valid(corrected_valid),.sample_i(corrected_i),.sample_q(corrected_q),
            .sample_expected(corrected_valid),.sample_discontinuity(cfo_cut),.sample_online(online),
            .locked(locked),.errors(errors),.adc_losses(adc_losses),.tmcc_errors(tmcc_errors),
            .ts_drops(ts_drops),.ts_errors(ts_errors),.rx_overruns(rx_overruns),.adc_restarts(adc_restarts),
            .rs_bad(rs_bad),.packets(packets),.tdata(td),.tuser(tu),.tvalid(tv),.tlast(tl),.tready(1'b1));
    end endgenerate
    assign kind=1;
    assign valid=tv;
    assign payload={monitor,tl,tu,td};
    assign status={adc_restarts,rx_overruns,ts_errors,ts_drops,packets,rs_bad,
                   tmcc_errors,adc_losses,errors};
endmodule
