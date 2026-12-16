// A bounded, ADC-clock survey. Rust's z^k carrier search specialized to k=8
// (TC8PSK), a low-pass/decimated spectrum, and a one-shot receive NCO.
module b2_coarse_cfo (
    input  wire clk, rst, iv,
    input  wire signed [15:0] i, q,
    output reg ov,
    output reg signed [15:0] oi, oq,
    output reg ready,
    output reg correction_active,
    output reg signed [31:0] frequency_step, // actual CFO, turns/valid ADC sample Q0.32
    output reg [31:0] training_samples    // valid ADC samples before the survey committed
);
    localparam integer L=12, N=1<<L, W=24, P=2*W+1;
    localparam [3:0] MEAN=0, FILL=1, FFT_READ=2, FFT_MATH=3, FFT_WRITE=4,
                     POWER_READ=5, POWER_MUL=6, POWER_COMPARE=7, DECIDE=8, TRACK=9,
                     POWER_LATCH=10, POWER_SUM=11, FILL_DRAIN=12, FFT_LATCH=13;
    reg [3:0] state;
    reg [15:0] p8_rom [0:4095];
    reg [31:0] twiddle_rom [0:N/2-1];
    reg [31:0] nco_rom [0:1023];
    reg [7:0] hann_rom [0:N-1];
    initial begin
        $readmemh("b2cfo_p8.mem", p8_rom);
        $readmemh("b2cfo_twiddle.mem", twiddle_rom);
        $readmemh("b2cfo_hann.mem", hann_rom);
        $readmemh("b2cfo_nco.mem", nco_rom);
    end

    // A gain-dependent LUT address range; not a carrier-dependent preset.
    reg survey_valid, input_conj;
    reg [15:0] ai, aq;
    always @(posedge clk) begin
        if (rst) survey_valid <= 0;
        else begin
            survey_valid <= iv;
            if (iv) begin
                ai <= i[15] ? -i : i;
                aq <= q[15] ? -q : q;
                input_conj <= i[15]^q[15];
            end
        end
    end
    wire [16:0] norm1 = {1'b0, ai}+{1'b0, aq};
    reg [11:0] mean_count;
    reg [28:0] mean_sum;
    wire [28:0] mean_next = mean_sum + {12'd0,norm1};
    function automatic [3:0] gain_shift(input [16:0] avg);
        integer k;
        begin
            gain_shift=0;
            for(k=4;k<=16;k=k+1)
                if(avg[k]) gain_shift=4'(k-4);
        end
    endfunction
    function automatic [5:0] lut_index(input [15:0] a, input [3:0] sh);
        reg [16:0] v;
        begin
            // Keep the guard bit; round half up and clamp including 63.5.
            v={a,1'b0} >> sh;
            lut_index=(|v[16:7] || &v[6:0]) ? 6'd63 : v[6:1]+{5'b0,v[0]};
        end
    endfunction
    function automatic [L-1:0] reverse_bits(input [L-1:0] a);
        integer n;
        begin
            for(n=0;n<L;n=n+1) reverse_bits[n]=a[L-1-n];
        end
    endfunction

    reg [3:0] amplitude_shift;
    reg p_valid, p_conj;
    reg [15:0] p_value;
    reg [L-1:0] load_k;
    reg [7:0] window_q;
    reg [2:0] dec_count;
    reg signed [10:0] accum_r, accum_i;
    wire signed [7:0] pr=p_value[15:8], pi_raw=p_value[7:0];
    wire signed [7:0] pi=p_conj ? -pi_raw : pi_raw;
    wire signed [10:0] sum_r=accum_r+{{3{pr[7]}},pr};
    wire signed [10:0] sum_i=accum_i+{{3{pi[7]}},pi};
    // Stream the completed groups through window multiply and into RAM.
    // The producer emits at most one group per eight input samples.
    wire group_done=state==FILL && p_valid && dec_count==7;
    reg window_valid, store;
    reg [L-1:0] window_addr, store_addr;
    reg signed [10:0] window_sum_r, window_sum_i;
    reg [7:0] window_coeff;
    reg signed [19:0] win_r, win_i;
    always @(posedge clk) begin
        if (rst) begin window_valid<=0; store<=0; end
        else begin
            window_valid<=group_done;
            if (group_done) begin
                window_addr<=reverse_bits(load_k);
                window_sum_r<=sum_r; window_sum_i<=sum_i;
                window_coeff<=window_q;
            end
            store<=window_valid;
            if (window_valid) begin
                store_addr<=window_addr;
                win_r<=window_sum_r*$signed({1'b0,window_coeff});
                win_i<=window_sum_i*$signed({1'b0,window_coeff});
            end
        end
    end

    // Each radix-2 pair differs in exactly one address bit, so address
    // parity puts its two words in distinct physical single-port banks.
    // Parity plus the low L-1 address bits is a bijective bank mapping.
    (* ram_style="block" *) reg [2*W-1:0] bank0[0:N/2-1];
    (* ram_style="block" *) reg [2*W-1:0] bank1[0:N/2-1];
    reg [L:0] half_span, block_base;
    reg [L-1:0] j, bin_k;
    reg [3:0] tw_shift;
    wire [L:0] addr_wide_a=block_base+{1'b0,j};
    wire [L:0] addr_wide_b=addr_wide_a+half_span;
    wire [L-1:0] addr_a=addr_wide_a[L-1:0], addr_b=addr_wide_b[L-1:0];
    wire [L-1:0] ram_a=store ? store_addr : state==POWER_READ ? bin_k : addr_a;
    wire [L-1:0] tw_index=j<<tw_shift;
    reg [2*W-1:0] port0_q, port1_q;
    reg bank_of_a_q;
    wire [2*W-1:0] ra_q=bank_of_a_q ? port1_q : port0_q;
    wire [2*W-1:0] rb_q=bank_of_a_q ? port0_q : port1_q;
    wire signed [W-1:0] ar=ra_q[2*W-1:W], aj=ra_q[W-1:0];
    wire signed [W-1:0] br=rb_q[2*W-1:W], bj=rb_q[W-1:0];
    reg [31:0] tw;
    reg signed [15:0] twr, twi;
    reg signed [W-1:0] butterfly_br, butterfly_bj;
    wire signed [W+15:0] cr=butterfly_br*twr, si=butterfly_bj*twi;
    wire signed [W+15:0] ci=butterfly_bj*twr, sr=butterfly_br*twi;
    reg signed [W+16:0] product_r, product_i;
    wire signed [W-1:0] rot_r=product_r[W+13:14], rot_i=product_i[W+13:14];

    reg [P-1:0] power_q, peak_power;
    reg [P+L-1:0] total_power;
    reg [L-1:0] best_bin;
    // Preserve the exact square/sum widths while separating RAM output,
    // multiplier banks, and the 49-bit sum for the 8 ns ADC clock.
    reg signed [W-1:0] power_sample_r, power_sample_i;
    reg [2*W-1:0] squared_r_q, squared_i_q;
    wire [P+L-1:0] peak_times_n={peak_power,{L{1'b0}}};
    // A conservative 24:1 peak-versus-mean gate; ignored below the gate.
    // Compare at widened precision rather than overflowing total_power*24.
    wire [P+L+4:0] threshold=({5'd0,total_power}<<4)+({5'd0,total_power}<<3);
    wire signed [31:0] computed_step=$signed({{(32-L){best_bin[L-1]}},best_bin}) <<<
                                           (32-L-6); // total decimation 8, power 8
    wire peak_ok=({5'd0,peak_times_n}>threshold);

    wire rd_a=state==FFT_READ || state==POWER_READ;
    wire wr_a=store || state==FFT_WRITE;
    wire en_a=rd_a || wr_a, en_b=state==FFT_READ || state==FFT_WRITE;
    wire bank_of_a=^ram_a, bank_of_b=^addr_b;
    wire a_to_0=en_a && !bank_of_a, a_to_1=en_a && bank_of_a;
    wire b_to_0=en_b && !bank_of_b, b_to_1=en_b && bank_of_b;
    wire [L-2:0] idx0=a_to_0 ? ram_a[L-2:0] : addr_b[L-2:0];
    wire [L-2:0] idx1=a_to_1 ? ram_a[L-2:0] : addr_b[L-2:0];
    wire wr0=a_to_0 ? wr_a : state==FFT_WRITE;
    wire wr1=a_to_1 ? wr_a : state==FFT_WRITE;
    wire signed [W-1:0] ra_r=store ? W'(win_r >>> 8) : ar+rot_r;
    wire signed [W-1:0] ra_i=store ? W'(win_i >>> 8) : aj+rot_i;
    wire signed [W-1:0] wb_r=ar-rot_r, wb_i=aj-rot_i;
    wire [2*W-1:0] port0_d=a_to_0 ? {ra_r,ra_i} : {wb_r,wb_i};
    wire [2*W-1:0] port1_d=a_to_1 ? {ra_r,ra_i} : {wb_r,wb_i};
    always @(posedge clk) if(a_to_0 || b_to_0) begin
        if(wr0) bank0[idx0]<=port0_d;
        else port0_q<=bank0[idx0];
    end
    always @(posedge clk) if(a_to_1 || b_to_1) begin
        if(wr1) bank1[idx1]<=port1_d;
        else port1_q<=bank1[idx1];
    end
    always @(posedge clk) if(rd_a) bank_of_a_q<=bank_of_a;
    always @(posedge clk) begin
        if(state==FFT_READ) tw<=twiddle_rom[tw_index[L-2:0]];
        if(survey_valid && state==FILL) begin
            p_value<=p8_rom[{lut_index(ai,amplitude_shift),lut_index(aq,amplitude_shift)}];
            p_conj<=input_conj;
        end
        window_q<=hann_rom[load_k];
    end

    always @(posedge clk) begin
        if(rst) begin
            state<=MEAN; ready<=0; correction_active<=0; frequency_step<=0; training_samples<=0;
            mean_count<=0; mean_sum<=0; amplitude_shift<=0;
            p_valid<=0; load_k<=0; dec_count<=0; accum_r<=0; accum_i<=0;
            half_span<=1; block_base<=0; j<=0; tw_shift<=L-1;
            product_r<=0; product_i<=0;
            bin_k<=0; peak_power<=0; total_power<=0; best_bin<=0; power_q<=0;
        end else begin
            p_valid<=survey_valid && state==FILL;
            if(iv && !ready) training_samples<=training_samples+1;
            case(state)
                MEAN: if(survey_valid) begin
                    mean_count<=mean_count+1'b1; mean_sum<=mean_next;
                    if(&mean_count) begin
                        amplitude_shift<=gain_shift(mean_next[28:12]);
                        state<=FILL;
                    end
                end
                FILL: if(p_valid) begin
                    dec_count<=dec_count+1'b1;
                    if(group_done) begin
                        accum_r<=0; accum_i<=0; load_k<=load_k+1'b1;
                        if(&load_k) state<=FILL_DRAIN;
                    end else begin
                        accum_r<=sum_r; accum_i<=sum_i;
                    end
                end
                FILL_DRAIN: if (store) state<=FFT_READ;
                FFT_READ: state<=FFT_LATCH;
                FFT_LATCH: begin
                    butterfly_br<=br; butterfly_bj<=bj;
                    twr<=tw[31:16]; twi<=tw[15:0];
                    state<=FFT_MATH;
                end
                FFT_MATH: begin
                    product_r<=$signed({cr[W+15],cr})+$signed({si[W+15],si});
                    product_i<=$signed({ci[W+15],ci})-$signed({sr[W+15],sr});
                    state<=FFT_WRITE;
                end
                FFT_WRITE: begin
                    state<=FFT_READ;
                    if(j == L'(half_span-1'b1)) begin
                        j<=0;
                        if(block_base+(half_span<<1)==(L+1)'(N)) begin
                            block_base<=0;
                            if (half_span==(L+1)'(N/2)) state<=POWER_READ;
                            else begin
                                half_span<=half_span<<1; tw_shift<=tw_shift-1'b1;
                            end
                        end else block_base<=block_base+(half_span<<1);
                    end else j<=j+1'b1;
                end
                POWER_READ: state<=POWER_LATCH;
                POWER_LATCH: begin
                    power_sample_r<=ar; power_sample_i<=aj;
                    state<=POWER_MUL;
                end
                POWER_MUL: begin
                    squared_r_q<=power_sample_r*power_sample_r;
                    squared_i_q<=power_sample_i*power_sample_i;
                    state<=POWER_SUM;
                end
                POWER_SUM: begin
                    power_q<={1'b0,squared_r_q}+{1'b0,squared_i_q};
                    state<=POWER_COMPARE;
                end
                POWER_COMPARE: begin
                    total_power<=total_power+{{L{1'b0}},power_q};
                    if(power_q>peak_power) begin peak_power<=power_q; best_bin<=bin_k; end
                    bin_k<=bin_k+1'b1;
                    state<=(&bin_k) ? DECIDE : POWER_READ;
                end
                DECIDE: begin
                    frequency_step<=peak_ok ? computed_step : 32'sd0;
                    // computed_step is zero iff best_bin is zero. Register
                    // the decision with ready, avoiding a wide decode on RX ingress.
                    correction_active<=peak_ok && (|best_bin);
                    ready<=1; state<=TRACK;
                end
                default: state<=TRACK;
            endcase
        end
    end

    reg [31:0] phase;
    reg v0, v1;
    reg signed [15:0] s_i, s_q;
    reg [31:0] phasor;
    wire signed [15:0] ncr=phasor[31:16], nci=phasor[15:0];
    wire signed [31:0] xc=s_i*ncr, ys=s_q*nci, yc=s_q*ncr, xs=s_i*nci;
    reg signed [32:0] nco_r, nco_i;
    function automatic signed [15:0] rounded_adc(input signed [32:0] acc);
        reg signed [32:0] v;
        begin
            v=(acc+33'sd8192) >>> 14;
            if(v>32767) rounded_adc=16'sh7fff;
            else if(v< -32768) rounded_adc=16'sh8000;
            else rounded_adc=v[15:0];
        end
    endfunction
    always @(posedge clk) begin
        if(rst) begin
            phase<=0; v0<=0; v1<=0; ov<=0;
        end else begin
            v0<=iv && ready;
            if(iv && ready) begin
                phase<=phase-frequency_step;
                phasor<=nco_rom[phase[31:22]]; s_i<=i; s_q<=q;
            end
            v1<=v0;
            if(v0) begin
                nco_r<=$signed({xc[31],xc})-$signed({ys[31],ys});
                nco_i<=$signed({yc[31],yc})+$signed({xs[31],xs});
            end
            ov<=v1;
            if(v1) begin oi<=rounded_adc(nco_r); oq<=rounded_adc(nco_i); end
        end
    end
endmodule
