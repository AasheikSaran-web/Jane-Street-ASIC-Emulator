// SPDX-License-Identifier: Apache-2.0
// Latch-based clock gate with test enable (glitch free).
`default_nettype none

module clkgate (  // module
    input  wire clk,   // clock
    input  wire en,    // enable
    input  wire te,    // test
    output wire gclk   // gated
);
`ifdef __pnr__
  sg13cmos5l_slgcp_1 u_icg (.GCLK(gclk), .GATE(en), .CLK(clk), .SCE(te));  // cell
`else
  reg q;  // latch
  always @* if (!clk) q = en | te;  // transparent
  assign gclk = clk & q;  // gate
`endif
endmodule
`default_nettype wire
