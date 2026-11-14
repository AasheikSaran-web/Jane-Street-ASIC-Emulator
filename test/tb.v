`default_nettype none
`timescale 1ns / 1ps
`ifdef GL_TEST
`endif
// Chip testbench: the pad model resolves chip drive against external drivers
// (open-drain/pull-up semantics: a line is low if anybody pulls it low).
module tb;
  reg clk = 0;
  reg rst_n = 0;
  reg [7:0] ui_in = 0;
  reg [7:0] ext_en = 0;      // external device drives uio[i] ...
  reg [7:0] ext_val = 8'hFF; // ... with this value
  wire [7:0] uo_out, uio_out, uio_oe;
  wire [7:0] uio_in;
  wire [7:0] chip_line = (uio_oe & uio_out) | ~uio_oe;      // released = pulled up
  wire [7:0] ext_line  = (ext_en & ext_val) | ~ext_en;
  assign uio_in = chip_line & ext_line;
  tt_um_protoemu dut (.ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in),
                      .uio_out(uio_out), .uio_oe(uio_oe), .ena(1'b1),
                      .clk(clk), .rst_n(rst_n));
endmodule
