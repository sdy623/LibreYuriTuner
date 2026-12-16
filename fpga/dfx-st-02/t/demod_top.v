module demod_top (
    input wire clk, core_reset, adc_clk, sample_reset, sample_valid,
    input wire signed [15:0] sample_i, sample_q,
    input wire [10:0] backend,
    output wire [1:0] kind,
    output wire online, locked, valid,
    output wire [100:0] payload,
    output wire [287:0] status
);

    wire iv,lost;
    wire [31:0] iq;
    iq_cdc fifo(.clk(clk),.core_reset(core_reset),.adc_clk(adc_clk),
        .sample_reset(sample_reset),.sample_valid(sample_valid),
        .sample_i(sample_i),.sample_q(sample_q),.online(online),
        .iv(iv),.iq(iq),.lost(lost));
    wire [12:0] k;
    wire [1:0] phase;
    wire [47:0] llrs;
    wire frame,failed,eq_fault;
    wire [203:0] bits;
    wire [31:0] rejected;
    wire [3:0] faults;
    terrestrial_payload rx(.clk(clk),.rst(core_reset),.restart(lost),
        .iv(iv),.i(iq[11:0]),.q(iq[27:16]),.ov(valid),.k(k),.phase(phase),
        .llrs(llrs),.frame_valid(frame),.bits(bits),.rejected(rejected),
        .faults(faults),.failed(failed),.equalizer_fault(eq_fault));
    // Static logic checks the decoded profile and drives ordered soft bits.
    wire bad,corrected,ready,ov,ob;
    wire [7:0] octet;
    // Two local entries make the partition outputs FF-driven. No
    // combinational round trip across partition pins, no fan-out of a
    // remotely generated reset directly into the Viterbi metric banks.
    (* DONT_TOUCH="TRUE" *) reg local_rst=1, credit=0;
    (* DONT_TOUCH="TRUE" *) reg [8:0] front;
    reg [8:0] spare;
    reg occupied;
    wire push=credit && backend[9];
    wire pop=occupied && ready;
    always @(posedge clk) begin
        local_rst<=backend[10] || core_reset;
        if(local_rst) begin
            occupied<=0; credit<=1;
        end else begin
            case ({push,pop})
                2'b10: begin
                    if(occupied) spare<=backend[8:0];
                    else front<=backend[8:0];
                    credit<=!occupied;
                    occupied<=1;
                end
                2'b01: begin
                    if(!credit) front<=spare;
                    occupied<=!credit;
                    credit<=1;
                end
                2'b11: front<=backend[8:0];
                default: ;
            endcase
        end
    end
    st02_fec fec(.clk(clk),.rst(local_rst),
       .iv(occupied),.layer_b(front[8]),.llr(front[7:0]),.ready(ready),
       .bad(bad),.corrected(corrected),.ov(ov),.ob(ob),.octet(octet));
    assign kind=2;
    assign locked=0;
    assign payload={37'd0,frame,phase,k,llrs};
    (* DONT_TOUCH="TRUE" *) reg [11:0] response;
    always @(posedge clk) response<=local_rst ? 12'd0 : {bad,corrected,ov,ob,octet};
    assign status={32'd0,response[11:10],credit,response[9:0],lost,failed,eq_fault,faults,rejected,bits};
endmodule
