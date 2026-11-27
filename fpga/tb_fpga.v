`default_nettype none
`timescale 1ns / 1ps
// FPGA core testbench: pads modelled as pulled-up open lines, UART pins driven by the test.
module tb_fpga;
  reg clk = 0;
  reg rst_n = 0;
  reg rxd = 1;
  wire txd;
  reg [7:0] ext_en = 0;
  reg [7:0] ext_val = 8'hFF;
  wire [7:0] pad_out, pad_oe;
  wire [7:0] chip_line = (pad_oe & pad_out) | ~pad_oe;
  wire [7:0] ext_line  = (ext_en & ext_val) | ~ext_en;
  wire [7:0] pad_in = chip_line & ext_line;
  wire [2:0] out_hi;
  wire [3:0] led;
  fpga_core #(.CPB(60)) dut (.clk(clk), .rst_n(rst_n), .uart_rx(rxd), .uart_tx(txd),
      .pad_out(pad_out), .pad_oe(pad_oe), .pad_in(pad_in), .in_hi(3'b111), .out_hi(out_hi), .led(led));
endmodule
