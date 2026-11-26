// SPDX-License-Identifier: Apache-2.0
// Line receiver: programmable clock recovery + symbol decode.  Nothing here is specific to a
// protocol: the sample clock is recovered by RE-SYNCHRONISING a phase counter on every input
// edge (so a sender whose clock differs is tracked across a whole frame), and the symbol stream
// is decoded according to a small configuration.  Bits are assembled LSB-first into a byte FIFO.
//
//   CODE   0 level      : bit = A at the sample point
//          1 transition : bit = (symbol unchanged since the previous interval)
//          2 two-phase  : an interval is two half-intervals; bit = (first half low, second half high)
//   INVERT flips every decoded bit          TWO_PIN: symbol = {A,B}, else symbol = {A}
//   START  frame begins when the symbol BECOMES startsym (previous symbol different)
//   END    0 none (host stops it) | 1 symbol == endsym at a sample point | 2 two-phase coding violation
//   PERIOD clocks per symbol interval (per half-interval for two-phase)
//
// Registers (word offsets):
//   0 CTRL (w: bit0 arm, bit1 abort, bit2 flush, bit3 clear) / STATUS (r: [0] active [1] end [2] empty
//     [3] full [4] overrun [11:8] fifo count)
//   1 CFG   [1:0] code [2] invert [3] two_pin [5:4] end mode [15:8] period
//   2 PADSEL [3:0] pad for A, [7:4] pad for B       3 FIFO (read = pop)
//   4 BITCOUNT (data bits since arm)                5 SYM  [1:0] startsym {A,B}, [3:2] endsym {A,B}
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
  reg [1:0]  code;  // coding
  reg        invert, two_pin;  // options
  reg [1:0]  endm;  // end mode
  reg [7:0]  period;  // period
  reg [1:0]  startsym, endsym;  // symbols
  reg [3:0]  pad_a, pad_b;  // pads
  assign sel_a = pad_a;  // select
  assign sel_b = pad_b;  // select

  reg        armed, active, eop, overrun;  // state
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
  wire w_pad  = we & (addr == 4'd2);  // pads
  wire w_sym  = we & (addr == 4'd5);  // symbols
  wire r_pop  = re & (addr == 4'd3);  // read

  wire [8:0] P     = {1'b0, period};  // period
  wire [8:0] Phalf = {2'b0, period[7:1]};  // half
  wire [8:0] twoP  = P << 1;  // cell

  wire [1:0] sym   = two_pin ? {a_s, b_s} : {a_s, 1'b0};  // symbol
  wire [1:0] psym  = two_pin ? {a_p, b_p} : {a_p, 1'b0};  // previous
  wire [1:0] ssym  = two_pin ? startsym : {startsym[1], 1'b0};  // start
  wire [1:0] esym  = two_pin ? endsym   : {endsym[1], 1'b0};  // end
  wire is_edge = two_pin ? ((a_s != a_p) | (b_s != b_p)) : (a_s != a_p);  // edge
  wire phase2  = (code == 2'd2);  // two-phase

  // two-phase phase snap
  wire [9:0] phr0 = {1'b0, ph} + {2'b0, Phalf};  // shifted
  wire [9:0] phr  = (phr0 >= {1'b0, twoP}) ? (phr0 - {1'b0, twoP}) : phr0;  // wrapped
  wire [8:0] snapped = (phr >= {1'b0, P}) ? P : 9'd0;  // snap

  reg        bit_v, bit_d, end_v;  // decode
  always @* begin  // combinational
    bit_v = 1'b0; bit_d = 1'b0; end_v = 1'b0;
    if (active) begin
      if (!phase2) begin
        if (ph == Phalf) begin
          if (endm == 2'd1 && sym == esym) end_v = 1'b1;  // end symbol
          else begin
            bit_v = 1'b1;
            bit_d = ((code == 2'd1) ? (sym == prev_sym) : a_s) ^ invert;  // decoded bit
          end
        end
      end else begin
        // an edge on this very cycle re-snaps the phase to this same point, so the decision is
        // taken on the NEXT cycle (otherwise a late edge decides twice)
        if (ph == P + Phalf && !is_edge) begin
          if (h0 != a_s) begin
            bit_v = 1'b1;
            bit_d = a_s ^ invert;  // second half level
          end else if (endm == 2'd2) end_v = 1'b1;  // violation
        end
      end
    end
  end

  reg        push_v;  // push
  reg [7:0]  push_d;  // data

  always @(posedge clk) begin  // sequential
    if (!rst_n) begin  // reset
      code <= 0; invert <= 0; two_pin <= 0; endm <= 0; period <= 8'd40; startsym <= 0; endsym <= 0;
      pad_a <= 0; pad_b <= 0;
      armed <= 0; active <= 0; eop <= 0; overrun <= 0;
      ph <= 0; a_m <= 1; b_m <= 0; a_s <= 1; b_s <= 0; a_p <= 1; b_p <= 0;
      prev_sym <= 2'b00; h0 <= 0; sh <= 0; nb <= 0; bitcnt <= 0;
      wp <= 0; rp <= 0; cnt <= 0;
    end else begin
      a_m <= a_in; b_m <= b_in; a_s <= a_m; b_s <= b_m; a_p <= a_s; b_p <= b_s;
      if (w_cfg) begin code <= wdata[1:0]; invert <= wdata[2]; two_pin <= wdata[3]; endm <= wdata[5:4]; period <= wdata[15:8]; end
      if (w_pad) begin pad_a <= wdata[3:0]; pad_b <= wdata[7:4]; end
      if (w_sym) begin startsym <= wdata[1:0]; endsym <= wdata[3:2]; end

      // ---- capture engine
      if (armed && !active) begin
        if (sym == ssym && psym != ssym) begin  // start symbol appears
          active <= 1'b1; armed <= 1'b0;
          ph <= 9'd1; prev_sym <= psym; nb <= 0; bitcnt <= 0; sh <= 0;
        end
      end else if (active) begin
        if (is_edge) begin
          if (!phase2) ph <= 9'd1;
          else         ph <= snapped + 9'd1;
        end else begin
          if (!phase2) ph <= (ph == P - 9'd1) ? 9'd0 : ph + 9'd1;
          else         ph <= (ph == twoP - 9'd1) ? 9'd0 : ph + 9'd1;
        end
        if (!phase2 && ph == Phalf) prev_sym <= sym;
        if (phase2 && ph == Phalf) h0 <= a_s;
        if (bit_v) begin
          sh <= {bit_d, sh[7:1]};
          nb <= nb + 4'd1;
          bitcnt <= (bitcnt == 16'hFFFF) ? bitcnt : bitcnt + 16'd1;
          if (nb == 4'd7) nb <= 0;
        end
        if (end_v) begin
          active <= 1'b0; eop <= 1'b1;
        end
      end

      // ---- FIFO
      push_v = 1'b0; push_d = 8'd0;
      if (active && bit_v && nb == 4'd7) begin push_v = 1'b1; push_d = {bit_d, sh[7:1]}; end
      if (active && end_v && nb != 4'd0) begin
        push_v = 1'b1;
        push_d = sh >> (4'd8 - nb);  // right-align a partial byte
      end
      if (w_ctrl && wdata[2]) begin wp <= 0; rp <= 0; cnt <= 0; end
      else begin
        if (push_v) begin
          if (cnt == 4'd8) overrun <= 1'b1;
          else begin fifo[wp] <= push_d; wp <= wp + 3'd1; end
        end
        if (r_pop && cnt != 0) rp <= rp + 3'd1;
        cnt <= cnt + ((push_v && cnt != 4'd8) ? 4'd1 : 4'd0) - ((r_pop && cnt != 0) ? 4'd1 : 4'd0);
      end

      if (w_ctrl) begin
        if (wdata[0]) begin armed <= 1'b1; active <= 1'b0; eop <= 1'b0; overrun <= 1'b0; nb <= 0; bitcnt <= 0; end
        if (wdata[1]) begin armed <= 1'b0; active <= 1'b0; end
        if (wdata[3]) begin eop <= 1'b0; overrun <= 1'b0; end
      end
    end
  end

  always @* begin  // readback
    case (addr)
      4'd0: rdata = {20'd0, cnt, 3'd0, overrun, (cnt == 4'd8), (cnt == 4'd0), eop, active};
      4'd1: rdata = {16'd0, period, 2'b0, endm, two_pin, invert, code};
      4'd2: rdata = {24'd0, pad_b, pad_a};
      4'd3: rdata = (cnt != 0) ? {24'd0, fifo[rp]} : 32'd0;
      4'd4: rdata = {16'd0, bitcnt};
      4'd5: rdata = {28'd0, endsym, startsym};
      default: rdata = 32'd0;
    endcase
  end
endmodule
`default_nettype wire
