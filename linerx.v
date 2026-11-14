// SPDX-License-Identifier: Apache-2.0
// Line receiver: hardware clock recovery + line decode for USB low-speed and
// 10BASE-T (Manchester).  The bit clock is recovered by RE-SYNCHRONISING a
// phase counter on every line edge (so a +-1.5% sender is tracked across a
// whole packet); bits are assembled LSB-first into an 8-deep byte FIFO.
//
//   mode 1  USB low-speed: inputs A=D+, B=D-.  NRZI decode (no transition = 1),
//           period = clocks per bit (40 @ 1.5 Mb/s, 60 MHz).  Armed on the first
//           K symbol; EOP (SE0) ends the packet.  Bit stuffing is NOT removed.
//   mode 2  Manchester: input A.  period = clocks per HALF bit (3 @ 10 Mb/s).
//           Armed on the first falling edge; a coding violation (idle) ends it.
//
// Registers (word offsets):
//   0 CTRL (w: bit0 arm, bit1 abort, bit2 flush, bit3 clear flags) / STATUS (r)
//       STATUS: [0] active [1] eop [2] empty [3] full [4] overrun [11:8] fifo count
//   1 CFG:    [1:0] mode, [15:8] period
//   2 PADSEL: [3:0] pad index for A, [7:4] pad index for B
//   3 FIFO:   read = pop a byte
//   4 BITCOUNT (read): data bits received since arm
`default_nettype none

module linerx (  // module
    input  wire        clk,  // clock
    input  wire        rst_n,  // reset
    input  wire        we,  // write
    input  wire        re,  // read
    input  wire [3:0]  addr,  // address
    input  wire [31:0] wdata,  // data
    output reg  [31:0] rdata,  // readback
    input  wire        a_in,  // input
    input  wire        b_in,  // input
    output wire [3:0]  sel_a,  // select
    output wire [3:0]  sel_b  // select
);
  reg [1:0]  mode;  // mode
  reg [7:0]  period;  // period
  reg [3:0]  pad_a, pad_b;
  assign sel_a = pad_a;  // select
  assign sel_b = pad_b;  // select

  reg        armed, active, eop, overrun;  // armed
  reg [8:0]  ph;  // phase
  reg        a_m, b_m, a_s, b_s, a_p, b_p;  // sync
  reg [1:0]  prev_sym;  // history
  reg        h0;  // half
  reg [7:0]  sh;  // shifter
  reg [3:0]  nb;  // count
  reg [15:0] bitcnt;  // bits

  reg [7:0]  fifo [0:7];  // fifo
  reg [2:0]  wp, rp;  // pointer
  reg [3:0]  cnt;  // count

  wire w_ctrl = we & (addr == 4'd0);  // control
  wire w_cfg  = we & (addr == 4'd1);  // config
  wire w_pad  = we & (addr == 4'd2);  // write
  wire r_pop  = re & (addr == 4'd3);  // read

  wire [8:0] P    = {1'b0, period};  // period
  wire [8:0] Phalf = {2'b0, period[7:1]};  // half
  wire edge_usb = (a_s != a_p) | (b_s != b_p);  // edge
  wire edge_man = (a_s != a_p);  // edge
  wire is_edge  = (mode == 2'd1) ? edge_usb : edge_man;  // edge
  wire [1:0] sym = {a_s, b_s};  // symbol

  // Manchester phase snap
  wire [8:0] twoP = P << 1;  // cell
  wire [9:0] phr0 = {1'b0, ph} + {2'b0, Phalf};  // phase
  wire [9:0] phr  = (phr0 >= {1'b0, twoP}) ? (phr0 - {1'b0, twoP}) : phr0;  // cell
  wire [8:0] snapped = (phr >= {1'b0, P}) ? P : 9'd0;  // snap

  reg        push_v;  // push
  reg [7:0]  push_d;  // push
  reg        bit_v, bit_d, end_v;  // bit

  always @* begin  // combinational
    bit_v = 1'b0; bit_d = 1'b0; end_v = 1'b0;
    if (active) begin
      if (mode == 2'd1) begin
        if (ph == Phalf) begin
          if (sym == 2'b00)      end_v = 1'b1;               // SE0 = EOP
          else if (sym != 2'b11) begin
            bit_v = 1'b1;
            bit_d = (sym == prev_sym);
          end
        end
      end else begin
        // an edge on this very cycle re-snaps the phase to this same point, so the
        // decision is taken on the NEXT cycle (otherwise a late edge decides twice)
        if (ph == P + Phalf && !edge_man) begin
          if (h0 != a_s) begin
            bit_v = 1'b1;
            bit_d = a_s;                                       // low->high = 1
          end else end_v = 1'b1;                               // violation / idle
        end
      end
    end
  end

  always @(posedge clk) begin  // sequential
    if (!rst_n) begin  // reset
      mode <= 0; period <= 8'd40; pad_a <= 0; pad_b <= 0;  // mode
      armed <= 0; active <= 0; eop <= 0; overrun <= 0;  // armed
      ph <= 0; a_m <= 1; b_m <= 0; a_s <= 1; b_s <= 0; a_p <= 1; b_p <= 0;  // phase
      prev_sym <= 2'b01; h0 <= 0; sh <= 0; nb <= 0; bitcnt <= 0;  // history
      wp <= 0; rp <= 0; cnt <= 0;  // pointer
    end else begin
      a_m <= a_in; b_m <= b_in; a_s <= a_m; b_s <= b_m; a_p <= a_s; b_p <= b_s;  // sync
      if (w_cfg) begin mode <= wdata[1:0]; period <= wdata[15:8]; end
      if (w_pad) begin pad_a <= wdata[3:0]; pad_b <= wdata[7:4]; end

      // ---- capture engine
      if (armed && !active) begin
        if ((mode == 2'd1 && sym == 2'b10 && {a_p, b_p} == 2'b01) ||
            (mode == 2'd2 && a_s == 1'b0 && a_p == 1'b1)) begin
          active <= 1'b1; armed <= 1'b0;  // active
          ph <= 9'd1; prev_sym <= 2'b01; nb <= 0; bitcnt <= 0; sh <= 0;  // phase
        end
      end else if (active) begin
        if (is_edge) begin
          if (mode == 2'd1) ph <= 9'd1;
          else              ph <= snapped + 9'd1;
        end else begin
          if (mode == 2'd1) ph <= (ph == P - 9'd1) ? 9'd0 : ph + 9'd1;
          else              ph <= (ph == twoP - 9'd1) ? 9'd0 : ph + 9'd1;
        end
        if (mode == 2'd1 && ph == Phalf && sym != 2'b00 && sym != 2'b11) prev_sym <= sym;
        if (mode == 2'd2 && ph == Phalf) h0 <= a_s;
        if (bit_v) begin
          sh <= {bit_d, sh[7:1]};  // shifter
          nb <= nb + 4'd1;  // count
          bitcnt <= (bitcnt == 16'hFFFF) ? bitcnt : bitcnt + 16'd1;  // bits
          if (nb == 4'd7) nb <= 0;
        end
        if (end_v) begin
          active <= 1'b0; eop <= 1'b1;  // active
        end
      end

      // ---- FIFO
      push_v = 1'b0; push_d = 8'd0;
      if (active && bit_v && nb == 4'd7) begin push_v = 1'b1; push_d = {bit_d, sh[7:1]}; end
      if (active && end_v && nb != 4'd0) begin
        push_v = 1'b1;
        push_d = sh >> (4'd8 - nb);
      end
      if (w_ctrl && wdata[2]) begin wp <= 0; rp <= 0; cnt <= 0; end
      else begin
        if (push_v) begin
          if (cnt == 4'd8) overrun <= 1'b1;
          else begin fifo[wp] <= push_d; wp <= wp + 3'd1; end
        end
        if (r_pop && cnt != 0) rp <= rp + 3'd1;
        cnt <= cnt + ((push_v && cnt != 4'd8) ? 4'd1 : 4'd0) - ((r_pop && cnt != 0) ? 4'd1 : 4'd0);  // count
      end

      if (w_ctrl) begin
        if (wdata[0]) begin armed <= 1'b1; active <= 1'b0; eop <= 1'b0; overrun <= 1'b0; nb <= 0; bitcnt <= 0; end
        if (wdata[1]) begin armed <= 1'b0; active <= 1'b0; end
        if (wdata[3]) begin eop <= 1'b0; overrun <= 1'b0; end
      end
    end
  end

  always @* begin  // combinational
    case (addr)  // select
      4'd0: rdata = {20'd0, cnt, 3'd0, overrun, (cnt == 4'd8), (cnt == 4'd0), eop, active};
      4'd1: rdata = {16'd0, period, 6'd0, mode};
      4'd2: rdata = {24'd0, pad_b, pad_a};
      4'd3: rdata = (cnt != 0) ? {24'd0, fifo[rp]} : 32'd0;
      4'd4: rdata = {16'd0, bitcnt};
      default: rdata = 32'd0;  // fallback
    endcase
  end
endmodule
`default_nettype wire
