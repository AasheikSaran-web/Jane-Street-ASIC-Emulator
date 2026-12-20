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
//   Generic stages added after the symbol decoder (all optional, all off at reset):
//   6 STUFF [3:0] run length N (0 off): the bit after N equal bits is dropped, and must differ from
//             them or a violation is flagged | [4] count ones only | [5] feed kept bits to the CRC engine
//             [6] a violation ends the frame | [11:8] end mode 3 run length
//   7 SPT   [7:0] sample point in clocks after an edge (0 = middle of the interval)
//   8 ECRC  [15:0] last bit number of the checked region: CRC feed and stuffing stop after it (0 = all)
//   9/10 REP0/REP1 reply channels: [15:0] bit number K, [16] enable, [18:17] condition (0 always,
//             1 CRC remainder zero, 2 nonzero), [19] also fire on a violation, [20] level driven,
//             [27:24] length in intervals.  A channel fires when bit K has been taken and the
//             condition holds, and drives its level from the next interval boundary.
//   PADSEL [11:8] pad for the reply output, [12] drive idle level while armed, [13] idle level
//   STATUS [5] violation [6] replying [7] CRC remainder zero      END mode 3: N+1 symbols == endsym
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
    input  wire        crc_zero,  // remainder
    output wire        crc_v,  // feed
    output wire        crc_b,  // feed
    output wire        rep_out,  // reply
    output wire        rep_oe,  // reply
    output wire [3:0]  sel_a,  // select
    output wire [3:0]  sel_b,  // select
    output wire [3:0]  sel_r  // select
);
  reg [1:0]  code;  // coding
  reg        invert, two_pin;  // options
  reg [1:0]  endm;  // end mode
  reg [7:0]  period;  // period
  reg [1:0]  startsym, endsym;  // symbols
  reg [3:0]  pad_a, pad_b, pad_r;  // pads
  assign sel_a = pad_a;  // select
  assign sel_b = pad_b;  // select
  assign sel_r = pad_r;  // select
  reg [3:0]  st_n, idle_n;  // stuffing
  reg        st_ones, crc_en, stop_v;  // options
  reg [7:0]  spt;  // sample
  reg [15:0] ecrc;  // crc
  reg [27:0] rp0, rp1;  // replies
  reg        idle_drv, idle_lvl;  // idle
  reg [3:0]  run, irun;  // runs
  reg        lastb, have, skip, viol;  // stuff
  reg        pend, pend_l, rep_act, rep_l;  // reply
  reg [3:0]  pend_n, rn;  // lengths
  reg [7:0]  rph;  // phase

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
  wire w_stf  = we & (addr == 4'd6);  // stuffing
  wire w_spt  = we & (addr == 4'd7);  // sample
  wire w_ecr  = we & (addr == 4'd8);  // crc
  wire w_rp0  = we & (addr == 4'd9);  // reply
  wire w_rp1  = we & (addr == 4'd10);  // reply
  wire r_pop  = re & (addr == 4'd3);  // read

  wire [8:0] P     = {1'b0, period};  // period
  wire [8:0] Phalf = {2'b0, period[7:1]};  // half
  wire [8:0] twoP  = P << 1;  // cell
  wire [8:0] Sp    = (spt == 8'd0) ? Phalf : {1'b0, spt};  // sample point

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
        if (ph == Sp) begin
          if (endm == 2'd1 && sym == esym) end_v = 1'b1;  // end symbol
          else if (endm == 2'd3 && idle_n != 4'd0 && irun >= idle_n) end_v = 1'b1;  // idle run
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

  wire stuff_on  = (st_n != 4'd0);  // stuffing
  wire is_stuff  = stuff_on & skip;  // dropped bit
  wire viol_now  = bit_v & is_stuff & (bit_d == lastb);  // violation
  wire data_v    = bit_v & ~is_stuff;  // kept bit
  wire endx      = end_v | (viol_now & stop_v);  // end
  wire [15:0] bn = bitcnt + 16'd1;  // next number
  assign crc_v = active & data_v & crc_en & ((ecrc == 16'd0) | (bn <= ecrc));  // feed
  assign crc_b = bit_d;  // feed bit
  wire c0ok = (rp0[18:17] == 2'd0) | ((rp0[18:17] == 2'd1) & crc_zero) | ((rp0[18:17] == 2'd2) & ~crc_zero);  // cond
  wire c1ok = (rp1[18:17] == 2'd0) | ((rp1[18:17] == 2'd1) & crc_zero) | ((rp1[18:17] == 2'd2) & ~crc_zero);  // cond
  wire fire0 = rp0[16] & active & ((data_v & (bn == rp0[15:0]) & c0ok) | (viol_now & rp0[19]));  // fire
  wire fire1 = rp1[16] & active & ((data_v & (bn == rp1[15:0]) & c1ok) | (viol_now & rp1[19]));  // fire
  wire bnd = pend & (ph == (phase2 ? twoP - 9'd1 : P - 9'd1));  // boundary
  assign rep_oe  = rep_act | (idle_drv & (armed | active | pend));  // drive
  assign rep_out = rep_act ? rep_l : idle_lvl;  // level

  reg        push_v;  // push
  reg [7:0]  push_d;  // data

  wire       pv_a = active && data_v && nb == 4'd7;  // full byte
  wire       pv_b = active && endx && nb != 4'd0;  // partial byte
  wire [7:0] pd_w = pv_b ? (sh >> (4'd8 - nb)) : {bit_d, sh[7:1]};  // data
  always @(posedge clk) begin  // fifo data
    if (!(w_ctrl && wdata[2]) && (pv_a || pv_b) && cnt != 4'd8) fifo[wp] <= pd_w;  // push
  end
  always @(posedge clk or negedge rst_n) begin  // sequential
    if (!rst_n) begin  // reset
      code <= 0; invert <= 0; two_pin <= 0; endm <= 0; period <= 8'd40; startsym <= 0; endsym <= 0;
      pad_a <= 0; pad_b <= 0; pad_r <= 4'd15;
      st_n <= 0; idle_n <= 0; st_ones <= 0; crc_en <= 0; stop_v <= 0; spt <= 0; ecrc <= 0;
      rp0 <= 0; rp1 <= 0; idle_drv <= 0; idle_lvl <= 1; run <= 0; irun <= 0; lastb <= 0; have <= 0;
      skip <= 0; viol <= 0; pend <= 0; pend_l <= 0; pend_n <= 0; rep_act <= 0; rep_l <= 0; rn <= 0; rph <= 0;
      armed <= 0; active <= 0; eop <= 0; overrun <= 0;
      ph <= 0; a_m <= 1; b_m <= 0; a_s <= 1; b_s <= 0; a_p <= 1; b_p <= 0;
      prev_sym <= 2'b00; h0 <= 0; sh <= 0; nb <= 0; bitcnt <= 0;
      wp <= 0; rp <= 0; cnt <= 0;
    end else begin
      a_m <= a_in; b_m <= b_in; a_s <= a_m; b_s <= b_m; a_p <= a_s; b_p <= b_s;
      if (w_cfg) begin code <= wdata[1:0]; invert <= wdata[2]; two_pin <= wdata[3]; endm <= wdata[5:4]; period <= wdata[15:8]; end
      if (w_pad) begin pad_a <= wdata[3:0]; pad_b <= wdata[7:4]; pad_r <= wdata[11:8]; idle_drv <= wdata[12]; idle_lvl <= wdata[13]; end
      if (w_stf) begin st_n <= wdata[3:0]; st_ones <= wdata[4]; crc_en <= wdata[5]; stop_v <= wdata[6]; idle_n <= wdata[11:8]; end
      if (w_spt) spt <= wdata[7:0];
      if (w_ecr) ecrc <= wdata[15:0];
      if (w_rp0) rp0 <= wdata[27:0];
      if (w_rp1) rp1 <= wdata[27:0];
      if (w_sym) begin startsym <= wdata[1:0]; endsym <= wdata[3:2]; end

      // ---- capture engine
      if (armed && !active) begin
        if (sym == ssym && psym != ssym) begin  // start symbol appears
          active <= 1'b1; armed <= 1'b0;
          ph <= 9'd1; prev_sym <= psym; nb <= 0; bitcnt <= 0; sh <= 0; run <= 0; irun <= 0; have <= 0; skip <= 0;
        end
      end else if (active) begin
        if (is_edge) begin
          if (!phase2) ph <= 9'd1;
          else         ph <= snapped + 9'd1;
        end else begin
          if (!phase2) ph <= (ph == P - 9'd1) ? 9'd0 : ph + 9'd1;
          else         ph <= (ph == twoP - 9'd1) ? 9'd0 : ph + 9'd1;
        end
        if (!phase2 && ph == Sp) prev_sym <= sym;
        if (phase2 && ph == Phalf) h0 <= a_s;
        if (bit_v) begin
          irun <= (sym == esym) ? ((irun == 4'd15) ? irun : irun + 4'd1) : 4'd0;
          if (stuff_on && (skip || ecrc == 16'd0 || bn <= ecrc)) begin  // stuffed region
            if (skip) begin skip <= 1'b0; run <= 4'd1; lastb <= bit_d; if (bit_d == lastb) viol <= 1'b1; end
            else begin
              lastb <= bit_d; have <= 1'b1;
              if (have && bit_d == lastb) begin
                run <= run + 4'd1;
                if (run + 4'd1 == st_n && (!st_ones || bit_d)) skip <= 1'b1;
              end else run <= 4'd1;
            end
          end
        end
        if (data_v) begin
          sh <= {bit_d, sh[7:1]};
          nb <= nb + 4'd1;
          bitcnt <= (bitcnt == 16'hFFFF) ? bitcnt : bitcnt + 16'd1;
          if (nb == 4'd7) nb <= 0;
        end
        if (endx) begin
          active <= 1'b0; eop <= 1'b1;
        end
      end

      // ---- reply sequencer
      if (!active && pend && !armed) ph <= (ph == (phase2 ? twoP - 9'd1 : P - 9'd1)) ? 9'd0 : ph + 9'd1;
      if (fire0 && !pend && !rep_act) begin pend <= 1'b1; pend_l <= rp0[20]; pend_n <= rp0[27:24]; end
      else if (fire1 && !pend && !rep_act) begin pend <= 1'b1; pend_l <= rp1[20]; pend_n <= rp1[27:24]; end
      if (bnd) begin pend <= 1'b0; rep_act <= (pend_n != 4'd0); rep_l <= pend_l; rn <= pend_n; rph <= 8'd0; end
      else if (rep_act) begin
        if (rph == period - 8'd1) begin
          rph <= 8'd0; rn <= rn - 4'd1;
          if (rn == 4'd1) rep_act <= 1'b0;
        end else rph <= rph + 8'd1;
      end

      // ---- FIFO
      push_v = 1'b0; push_d = 8'd0;
      if (active && data_v && nb == 4'd7) begin push_v = 1'b1; push_d = {bit_d, sh[7:1]}; end
      if (active && endx && nb != 4'd0) begin
        push_v = 1'b1;
        push_d = sh >> (4'd8 - nb);  // right-align a partial byte
      end
      if (w_ctrl && wdata[2]) begin wp <= 0; rp <= 0; cnt <= 0; end
      else begin
        if (push_v) begin
          if (cnt == 4'd8) overrun <= 1'b1;
          else begin wp <= wp + 3'd1; end
        end
        if (r_pop && cnt != 0) rp <= rp + 3'd1;
        cnt <= cnt + ((push_v && cnt != 4'd8) ? 4'd1 : 4'd0) - ((r_pop && cnt != 0) ? 4'd1 : 4'd0);
      end

      if (w_ctrl) begin
        if (wdata[0]) begin armed <= 1'b1; active <= 1'b0; eop <= 1'b0; overrun <= 1'b0; nb <= 0; bitcnt <= 0; viol <= 1'b0; pend <= 1'b0; end
        if (wdata[1]) begin armed <= 1'b0; active <= 1'b0; pend <= 1'b0; rep_act <= 1'b0; end
        if (wdata[3]) begin eop <= 1'b0; overrun <= 1'b0; viol <= 1'b0; end
      end
    end
  end

  always @* begin  // readback
    case (addr)
      4'd0: rdata = {20'd0, cnt, crc_zero, rep_act, viol, overrun, (cnt == 4'd8), (cnt == 4'd0), eop, active};
      4'd1: rdata = {16'd0, period, 2'b0, endm, two_pin, invert, code};
      4'd2: rdata = {18'd0, idle_lvl, idle_drv, pad_r, pad_b, pad_a};
      4'd3: rdata = (cnt != 0) ? {24'd0, fifo[rp]} : 32'd0;
      4'd4: rdata = {16'd0, bitcnt};
      4'd5: rdata = {28'd0, endsym, startsym};
      4'd6: rdata = {20'd0, idle_n, 1'b0, stop_v, crc_en, st_ones, st_n};
      4'd7: rdata = {24'd0, spt};
      4'd8: rdata = {16'd0, ecrc};
      4'd9: rdata = {4'd0, rp0};
      4'd10: rdata = {4'd0, rp1};
      default: rdata = 32'd0;
    endcase
  end
endmodule
`default_nettype wire
