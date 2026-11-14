`default_nettype none
`timescale 1ns / 1ps
module tb_lane;
  reg clk = 0;
  reg rst_n = 0;
  reg we = 0, re = 0;
  reg [5:0] addr = 0;
  reg [31:0] wdata = 0;
  reg [3:0] pin_in_raw = 4'hF;
  wire [31:0] rdata;
  wire [3:0] pin_out, pin_oe;
  lane dut (.clk(clk), .rst_n(rst_n), .we(we), .re(re), .addr(addr),
            .wdata(wdata), .rdata(rdata), .pin_in_raw(pin_in_raw),
            .pin_out(pin_out), .pin_oe(pin_oe));
endmodule
