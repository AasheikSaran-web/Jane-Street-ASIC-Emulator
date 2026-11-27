// SPDX-License-Identifier: Apache-2.0
// Digilent Arty A7 top: 100 MHz -> 60 MHz (MMCM), USB-UART bridge, chip pads on Pmod JA/JB.
//   JA[7:0] = uio[7:0]   JB[2:0] = ui_in[7:5]   JB[5:3] = uo_out[7:5]
`default_nettype none
module top_arty (
    input  wire       clk100,  // board clock
    input  wire       btn_rst,  // reset button
    input  wire       uart_txd_in,  // from PC
    output wire       uart_rxd_out,  // to PC
    inout  wire [7:0] ja,  // Pmod JA
    input  wire [2:0] jb_in,  // Pmod JB
    output wire [2:0] jb_out,  // Pmod JB
    output wire [3:0] led  // LEDs
);
  wire clk_fb, clk60_u, clk60, locked;
  MMCME2_BASE #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(6.0), .DIVCLK_DIVIDE(1),
                .CLKOUT0_DIVIDE_F(10.0)) u_mmcm (
      .CLKIN1(clk100), .CLKFBIN(clk_fb), .CLKFBOUT(clk_fb), .CLKOUT0(clk60_u),
      .LOCKED(locked), .PWRDWN(1'b0), .RST(1'b0));
  BUFG u_bufg (.I(clk60_u), .O(clk60));

  reg [3:0] rs = 4'd0;
  always @(posedge clk60) rs <= {rs[2:0], locked & ~btn_rst};
  wire rst_n = rs[3];

  wire [7:0] po, pe;
  wire [3:0] ld;
  fpga_core #(.CPB(60)) u_core (.clk(clk60), .rst_n(rst_n), .uart_rx(uart_txd_in), .uart_tx(uart_rxd_out),
                                .pad_out(po), .pad_oe(pe), .pad_in(ja), .in_hi(jb_in), .out_hi(jb_out), .led(ld));
  genvar i;
  generate for (i = 0; i < 8; i = i + 1) begin : g_pad
    assign ja[i] = pe[i] ? po[i] : 1'bz;
  end endgenerate
  assign led = {ld[3:1], locked};
endmodule
`default_nettype wire
