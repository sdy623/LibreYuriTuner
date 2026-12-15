// Offline candidate: 1024 accepted Air.main symbols, synchronous read port.
// Same decoder clock for control/read. Never drive Air.ready or gate RX.
module symbol_tap (
    input wire clk, reset, arm, release_bank, locked, abort_capture,
    input wire [31:0] epoch,
    input wire mv, take,
    input wire signed [11:0] mi, mq,
    input wire [2:0] mf,
    input wire [15:0] mp,
    input wire [9:0] read_index,
    output reg [42:0] sample,
    output reg busy, frozen,
    output reg [31:0] captured_epoch, rejected, cancelled
);
    reg [42:0] bank [0:1023];
    reg [9:0] index;
    always @(posedge clk) begin
        sample <= bank[read_index];
        if (reset) begin
            index <= 0; busy <= 0; frozen <= 0;
            captured_epoch <= 0; rejected <= 0; cancelled <= 0;
        end else begin
            if (arm && (busy || frozen || !locked || abort_capture))
                rejected <= rejected + 1;
            if (frozen) begin
                if (release_bank) frozen <= 0;
            end else if (busy) begin
                if (!locked || abort_capture || epoch != captured_epoch) begin
                    busy <= 0;
                    cancelled <= cancelled + 1;
                end else if (mv && take) begin
                    bank[index] <= {mf,mp,mq,mi};
                    index <= index + 1;
                    if (&index) begin
                        frozen <= 1;
                        busy <= 0;
                    end
                end
            end else if (arm && locked && !abort_capture) begin
                captured_epoch <= epoch;
                index <= 0;
                busy <= 1;
            end
        end
    end
endmodule
