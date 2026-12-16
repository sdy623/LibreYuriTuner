// Test-only partition stand-in. Select injected observation by sample_i.
// Does not replace any RTL in synthesis or in the end-to-end IQ replay.
module demod_top(
    input wire clk,core_reset,adc_clk,sample_reset,sample_valid,
    input wire signed [15:0] sample_i,sample_q,
    input wire [10:0] backend,output wire [1:0] kind,
    output wire online,locked,valid,output wire [100:0] payload,
    output wire [287:0] status
);
    reg [17:0] t;
    always @(posedge clk) if(core_reset) t<=0;else if(!(&t)) t<=t+1'b1;
    wire [3:0] test=sample_i[3:0];
    assign online=!sample_reset;
    assign kind=2;
    assign locked=0;
    assign valid=(test==4 && t<5617) || (test==5 && t==0);
    wire frame=(test==1 && t==12) || (test==6 && (t==12 || t==13));
    wire [203:0] bits={1'b0,16'h35ee,9'h00f,1'b0,test==1 ? 40'h0 : 40'h92c5a59fff,137'h0};
    assign payload={37'd0,frame,2'd0,test==5 ? 13'd1 : t[12:0],48'd0};
    wire send=(test==2 || test==7) && t<188;
    wire [7:0] data=test==7 && t==0 ? 8'h47 : 8'h0;
    assign status={32'd0,test==3 && t==0,1'b0,1'b1,send,1'b1,data,
                   test==8 && t==1,6'd0,32'd0,bits};
endmodule
