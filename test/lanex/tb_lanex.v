`default_nettype none
`timescale 1ns / 1ps
module tb_lanex;
  reg clk = 0, rst_n = 0, we = 0, re = 0;
  reg [6:0] addr = 0;
  reg [31:0] wdata = 0;
  reg [7:0] pin_in_raw = 8'hFF;
  wire [31:0] rdata;
  wire [7:0] pin_out, pin_oe;
  lanex dut (.clk(clk), .rst_n(rst_n), .we(we), .re(re), .addr(addr), .wdata(wdata),
             .rdata(rdata), .pin_in_raw(pin_in_raw), .pin_out(pin_out), .pin_oe(pin_oe));
endmodule
