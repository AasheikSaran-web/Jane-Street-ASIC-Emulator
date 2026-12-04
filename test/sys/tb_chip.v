`default_nettype none
`timescale 1ns / 1ps
// Chip testbench: the pad model resolves chip drive against external drivers
// (open-drain/pull-up semantics: a line is low if anybody pulls it low).
module tb_chip;
  reg clk = 0;
  reg rst_n = 0;
  reg [7:0] ui_in = 0;
  reg [7:0] ext_en = 0;      // external device drives uio[i] ...
  reg [7:0] ext_val = 8'hFF; // ... with this value
  wire [7:0] uo_out, uio_out, uio_oe;
  wire [7:0] uio_in;
  wire [7:0] chip_line = (uio_oe & uio_out) | ~uio_oe;      // released = pulled up
  // Single-bit device drive (1 = released) and observation wires, for third-party models
  reg d0 = 1, d1 = 1, d2 = 1, d3 = 1, d4 = 1, d5 = 1, d6 = 1, d7 = 1;
  wire [7:0] ext_line  = ((ext_en & ext_val) | ~ext_en) & {d7, d6, d5, d4, d3, d2, d1, d0};
  wire p0 = uio_in[0], p1 = uio_in[1], p2 = uio_in[2], p3 = uio_in[3];
  wire p4 = uio_in[4], p5 = uio_in[5], p6 = uio_in[6], p7 = uio_in[7];
  assign uio_in = chip_line & ext_line;
  tt_um_protoemu dut (.ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in),
                      .uio_out(uio_out), .uio_oe(uio_oe), .ena(1'b1),
                      .clk(clk), .rst_n(rst_n));
endmodule
