// SPDX-License-Identifier: Apache-2.0
// Board-independent FPGA wrapper: the ASIC top + UART bridge to the host nibble port.
`default_nettype none
module fpga_core #(parameter CPB = 60) (
    input  wire       clk,  // clock
    input  wire       rst_n,  // reset
    input  wire       uart_rx,  // from PC
    output wire       uart_tx,  // to PC
    output wire [7:0] pad_out,  // uio out
    output wire [7:0] pad_oe,  // uio enable
    input  wire [7:0] pad_in,  // uio in
    input  wire [2:0] in_hi,  // ui_in[7:5]
    output wire [2:0] out_hi,  // uo_out[7:5]
    output wire [3:0] led  // status
);
  wire [3:0] hn, bn;  // nibbles
  wire       hv, bv;  // valid
  wire [7:0] uo;  // outputs
  uart_bridge #(.CPB(CPB)) u_br (.clk(clk), .rst_n(rst_n), .rxd(uart_rx), .txd(uart_tx),
                                .nib(bn), .nval(bv), .rnib(uo[3:0]), .rval(uo[4]));
  tt_um_protoemu u_chip (.ui_in({in_hi, bv, bn}), .uo_out(uo), .uio_in(pad_in),
                         .uio_out(pad_out), .uio_oe(pad_oe), .ena(1'b1), .clk(clk), .rst_n(rst_n));
  assign out_hi = uo[7:5];
  reg [24:0] hb;  // heartbeat
  always @(posedge clk) hb <= hb + 25'd1;
  assign led = {hb[24], uart_tx, uart_rx, rst_n};
endmodule
`default_nettype wire
