// SPDX-License-Identifier: Apache-2.0
// Wide horizontal-microcode lane ("lane X"): superset features of lane.v for
// protocols that need more pins / more steps / multi-bit transfers.
//   * 8 pins, 32 steps x 48-bit words, 5-bit loop counter
//   * multi-pin shifter: WIDTH 1/2/4 bits per step (parallel buses)
//   * TX source: FIFO pop, CONST register (address compare), or all-ones
//   * two programmable edge detectors (sticky flags): pin, edge type, optional level qualifier on a 2nd pin
// Exact semantics: docs/lanex_spec.md, executable model tools/lanex_model.py.
//
// [47] CAPTURE: cap <= timer, timer restarts (CSR 6 = cap, CSR 7 = live timer).
// Word: [7:0] PIN_OUT [15:8] PIN_OE (OUT=1,OE=0 = KEEP) [16] SHIFT_EN [17] DIR
//   [18] SAMPLE_EN [19] HOLD_LOAD [20] ITER_LOAD [21] ITER_DEC [26:22] COND
//   [31:27] ADDR [39:32] IMM [41:40] TXSRC(0 none,1 pop,2 const,3 ones)
//   [42] RX_PUSH [44:43] WIDTH(0:1 1:2 2:4) [46:45] EVCLR (b0 ev0, b1 ev1)
// COND: 0 never 1 always 2 iter!=0 3 iter==0 4-11 pin n high 12-19 pin n low
//   20 txf!=0 21 mismatch 22 ev0(take+clear) 23 ev1(take+clear)
//   24 !ev0 25 !ev1 31 HALT (others: never)
`default_nettype none

module lanex (  // module
    input  wire        clk,  // clock
    input  wire        rst_n,  // reset
    input  wire        we,  // write
    input  wire        re,  // read
    input  wire [6:0]  addr,  // address
    input  wire [31:0] wdata,  // data
    output reg  [31:0] rdata,  // readback
    input  wire [7:0]  pin_in_raw,  // pads
    output wire [7:0]  pin_out,  // drive
    output wire [7:0]  pin_oe  // enable
);
`ifdef FPGA
  reg  [31:0] mlo [0:31];  // table
`else
  wire [31:0] mlo [0:31];  // table
`endif
`ifdef FPGA
  reg  [15:0] mhi [0:31];  // table
`else
  wire [15:0] mhi [0:31];  // table
`endif
  reg [15:0] tick_div;  // divider
  reg [15:0] pincfg;      // [2:0] data base [5:3] sample base [6] od_data
  reg [7:0]  idle_out, idle_oe, konst;  // idle

  reg        running, done;  // active
  reg [4:0]  pc;  // counter
  reg [47:0] cw;  // current
  reg [15:0] tick_cnt;  // timer
  reg [7:0]  hold_cnt;  // hold
  reg [4:0]  iter;  // loop
  reg [7:0]  tx_sh, rx_sh;  // transmit
  reg        last_bit;  // compare
  reg [7:0]  pout, poe;  // output
  reg [7:0]  pin_m, pin_s, pin_sp;  // sync
  reg        fl_ev0, fl_ev1;  // event
  reg [9:0]  ev0cfg, ev1cfg;  // detector config: [2:0] pin [4:3] edge(1 rise 2 fall 3 any) [5] qualify [8:6] qual pin [9] qual level
  reg [15:0] tmr, cap;      // timer
  reg        tx_underrun, rx_overrun, tx_overflow;  // flag

  reg [7:0]  txf [0:3];  // fifo
  reg [7:0]  rxf [0:3];  // fifo
  reg [1:0]  txw, txr, rxw, rxr;  // pointer
  reg [2:0]  txc, rxc;  // count

  assign pin_out = pout;  // drive
  assign pin_oe  = poe;  // enable

  wire [2:0] data_base   = pincfg[2:0];  // base
  wire [2:0] sample_base = pincfg[5:3];  // base
  wire       od_data     = pincfg[6];  // drain

  // ------------------------------------------------------------ bus decode
  wire is_csr = (addr[6:5] == 2'b00);  // select
  wire is_lo  = (addr[6:5] == 2'b01);  // select
  wire is_hi  = (addr[6:5] == 2'b10);  // select
  wire w_ctrl = we & is_csr & (addr[4:0] == 5'd0);  // control
  wire w_div  = we & is_csr & (addr[4:0] == 5'd1);  // divider
  wire w_cfg  = we & is_csr & (addr[4:0] == 5'd2);  // config
  wire w_idle = we & is_csr & (addr[4:0] == 5'd3);  // idle
  wire w_tx   = we & is_csr & (addr[4:0] == 5'd4);  // push
  wire w_const= we & is_csr & (addr[4:0] == 5'd5);  // write
  wire r_rx   = re & is_csr & (addr[4:0] == 5'd4);  // pop
  wire c_start_w = w_ctrl & wdata[0];  // start
  wire c_abort_w = w_ctrl & wdata[1];  // abort
  wire c_flush_w = w_ctrl & wdata[2];  // flush
  wire c_clear_w = w_ctrl & wdata[3];  // clear
  wire c_idle_w  = w_ctrl & wdata[4];  // idle
  reg  c_start, c_abort, c_flush, c_clear, c_idle;  // pipeline
  always @(posedge clk or negedge rst_n) begin  // sequential
    if (!rst_n) begin  // reset
      c_start <= 1'b0; c_abort <= 1'b0; c_flush <= 1'b0; c_clear <= 1'b0; c_idle <= 1'b0;  // pipeline
    end else begin
      c_start <= c_start_w; c_abort <= c_abort_w; c_flush <= c_flush_w;  // pipeline
      c_clear <= c_clear_w; c_idle <= c_idle_w;  // pipeline
    end
  end

  reg [31:0] status_w;  // status
  always @* begin  // combinational
    status_w        = 32'b0;
    status_w[0]     = running;
    status_w[1]     = done;
    status_w[2]     = (txc == 3'd4);
    status_w[3]     = (txc == 3'd0);
    status_w[4]     = (rxc == 3'd4);
    status_w[5]     = (rxc == 3'd0);
    status_w[6]     = tx_underrun;
    status_w[7]     = rx_overrun;
    status_w[8]     = tx_overflow;
    status_w[11:9]  = txc;
    status_w[14:12] = rxc;
    status_w[20:16] = pc;
    status_w[21]    = fl_ev0;
    status_w[22]    = fl_ev1;
  end

  always @* begin  // combinational
    rdata = 32'b0;
    if (is_lo)      rdata = mlo[addr[4:0]];
    else if (is_hi) rdata = {16'b0, mhi[addr[4:0]]};
    else if (is_csr) case (addr[4:0])
      5'd0: rdata = status_w;
      5'd1: rdata = {16'b0, tick_div};
      5'd2: rdata = {16'b0, pincfg};
      5'd3: rdata = {16'b0, idle_oe, idle_out};
      5'd4: rdata = (rxc != 0) ? {24'b0, rxf[rxr]} : 32'b0;
      5'd5: rdata = {24'b0, konst};
      5'd6: rdata = {16'b0, cap};  // captured
      5'd7: rdata = {16'b0, tmr};  // live
      5'd8: rdata = {22'b0, ev0cfg};
      5'd9: rdata = {22'b0, ev1cfg};
      default: rdata = 32'b0;  // fallback
    endcase
  end

  // --------------------------------------------------------- current step
  wire        x_shift = cw[16];  // shift
  wire        x_dir   = cw[17];  // direction
  wire        x_samp  = cw[18];  // sample
  wire [4:0]  x_cond  = cw[26:22];  // condition
  wire [4:0]  x_addr  = cw[31:27];  // target
  wire        x_push  = cw[42];  // push
  wire [1:0]  x_w     = cw[44:43];  // width
  wire [2:0]  x_wl    = (x_w == 2'd1) ? 3'd2 : (x_w == 2'd2) ? 3'd4 : 3'd1;  // width

  reg  tz;  // zero
  wire step_end = running & tz;  // boundary

  reg cond_true;  // branch
  always @* begin  // combinational
    cond_true = 1'b0;
    if (x_cond == 5'd1)                          cond_true = 1'b1;
    else if (x_cond == 5'd2)                     cond_true = (iter != 5'd0);
    else if (x_cond == 5'd3)                     cond_true = (iter == 5'd0);
    else if (x_cond >= 5'd4 && x_cond <= 5'd11)  cond_true = pin_s[x_cond - 5'd4];
    else if (x_cond >= 5'd12 && x_cond <= 5'd19) cond_true = ~pin_s[x_cond - 5'd12];
    else if (x_cond == 5'd20)                    cond_true = (txc != 3'd0);
    else if (x_cond == 5'd21)                    cond_true = (pin_s[sample_base] != last_bit);
    else if (x_cond == 5'd22)                    cond_true = fl_ev0;
    else if (x_cond == 5'd23)                    cond_true = fl_ev1;
    else if (x_cond == 5'd24)                    cond_true = ~fl_ev0;
    else if (x_cond == 5'd25)                    cond_true = ~fl_ev1;
  end

  wire halt_now = step_end & (x_cond == 5'd31);  // halt
  wire [4:0] nxt_pc = cond_true ? x_addr : (pc + 5'd1);  // next
  wire start_now = c_start & ~running & ~c_abort;  // start
  wire enter     = start_now | (step_end & ~halt_now & ~c_abort);  // entry
  wire [4:0] enter_pc = start_now ? 5'd0 : nxt_pc;  // target
  wire [4:0]  ta = x_addr + 5'd1;  // target next
  wire [4:0]  na = pc + 5'd2;  // sequential next
  wire [3:0]  pnh_d = start_now ? 4'b0001 : (cond_true ? (4'd1 << ta[4:3]) : (4'd1 << na[4:3]));  // high one-hot
  wire [7:0]  pnl_d = start_now ? 8'b00000010 : (cond_true ? (8'd1 << ta[2:0]) : (8'd1 << na[2:0]));  // low one-hot
  wire [47:0] tw [0:31];  // word
  genvar wi, sl, bt, gh, gl;
  generate
    for (wi = 0; wi < 32; wi = wi + 1) begin : g_tw
      assign tw[wi] = {mhi[wi], mlo[wi]};  // word
    end
  endgenerate
  wire [47:0] ew_t, ew_n;  // taken, sequential
  wire [47:0] ew_0 = {mhi[5'd0], mlo[5'd0]};  // first
  wire [47:0] ew = start_now ? ew_0 : (cond_true ? ew_t : ew_n);  // entry
  wire [3:0]  xah_d = 4'd1 << ew[31:30];  // high one-hot
  wire [7:0]  xal_d = 8'd1 << ew[29:27];  // low one-hot
  always @(posedge clk) begin  // fifo data
    if (!c_flush && w_tx && txc != 3'd4) txf[txw] <= wdata[7:0];  // push
    if (!c_flush && rx_push_ok)          rxf[rxw] <= rx_n;  // push
  end
  generate
    for (sl = 0; sl < 8; sl = sl + 1) begin : g_sl
      wire [23:0] sq;  // slice select
      rep_reg #(.W(24), .RV({8'b00000010, 4'b0001, 8'b00000001, 4'b0001})) u_sel (
          .clk(clk), .rst_n(rst_n), .en(enter), .d({pnl_d, pnh_d, xal_d, xah_d}), .q(sq));  // replica
      wire [3:0] xah = sq[3:0];  // high
      wire [7:0] xal = sq[11:4];  // low
      wire [3:0] pnh = sq[15:12];  // high
      wire [7:0] pnl = sq[23:16];  // low
      for (bt = 0; bt < 6; bt = bt + 1) begin : g_b
        wire [3:0] ct, cn;  // group
        for (gh = 0; gh < 4; gh = gh + 1) begin : g_h
          wire [7:0] col;  // column
          for (gl = 0; gl < 8; gl = gl + 1) begin : g_l
            assign col[gl] = tw[gh*8+gl][6*sl+bt];  // bit
          end
          assign ct[gh] = |(xal & col);  // taken
          assign cn[gh] = |(pnl & col);  // sequential
        end
        assign ew_t[6*sl+bt] = |(xah & ct);  // taken
        assign ew_n[6*sl+bt] = |(pnh & cn);  // sequential
      end
    end
  endgenerate

  wire take_ev0 = step_end & (x_cond == 5'd22) & fl_ev0;  // take
  wire take_ev1 = step_end & (x_cond == 5'd23) & fl_ev1;  // take

  // programmable edge detectors
  wire a0 = pin_s[ev0cfg[2:0]], p0 = pin_sp[ev0cfg[2:0]];
  wire a1 = pin_s[ev1cfg[2:0]], p1 = pin_sp[ev1cfg[2:0]];
  wire e0 = (ev0cfg[4:3] == 2'd1) ? (~p0 & a0) : (ev0cfg[4:3] == 2'd2) ? (p0 & ~a0) : (ev0cfg[4:3] == 2'd3) ? (p0 ^ a0) : 1'b0;
  wire e1 = (ev1cfg[4:3] == 2'd1) ? (~p1 & a1) : (ev1cfg[4:3] == 2'd2) ? (p1 & ~a1) : (ev1cfg[4:3] == 2'd3) ? (p1 ^ a1) : 1'b0;
  wire q0 = ~ev0cfg[5] | (pin_s[ev0cfg[8:6]] == ev0cfg[9]);
  wire q1 = ~ev1cfg[5] | (pin_s[ev1cfg[8:6]] == ev1cfg[9]);
  wire set_ev0 = e0 & q0;  // set
  wire set_ev1 = e1 & q1;  // set

  // ----------------------------------------------------------- exit actions
  reg [3:0] gs;  // sample
  integer k;
  always @* begin  // combinational
    gs = 4'd0;
    for (k = 0; k < 4; k = k + 1)
      if (k < x_wl) gs[k] = pin_s[(sample_base + k) & 7];
  end
  wire do_rx = step_end & x_samp;  // receive
  reg [7:0] rx_n;  // next
  always @* begin  // combinational
    rx_n = rx_sh;
    if (do_rx) begin
      if (x_dir) rx_n = (rx_sh << x_wl) | {4'd0, gs};
      else       rx_n = (rx_sh >> x_wl) | ({4'd0, gs} << (4'd8 - {1'b0, x_wl}));
    end
  end
  wire rx_push_ok  = step_end & x_push & (rxc != 3'd4);  // push
  wire rx_push_ovf = step_end & x_push & (rxc == 3'd4);  // overflow

  // ---------------------------------------------------------- entry actions
  wire [1:0] e_txs   = ew[41:40];  // source
  wire       e_shift = ew[16];  // shift
  wire       e_dir   = ew[17];  // direction
  wire       e_iload = ew[20];  // load
  wire       e_idec  = ew[21];  // decrement
  wire [7:0] e_imm   = ew[39:32];  // immediate
  wire       e_hold  = ew[19];  // hold
  wire [1:0] e_w     = ew[44:43];  // width
  wire [2:0] e_wl    = (e_w == 2'd1) ? 3'd2 : (e_w == 2'd2) ? 3'd4 : 3'd1;  // width

  wire        pop_ok  = enter & (e_txs == 2'd1) & (txc != 3'd0);  // pop
  wire        pop_und = enter & (e_txs == 2'd1) & (txc == 3'd0);  // underrun
  wire [7:0]  tx_pop_v = (txc == 3'd0) ? 8'hFF : txf[txr];  // count
  reg  [7:0]  tx_a;  // source
  always @* begin  // combinational
    tx_a = tx_sh;
    if (enter) begin
      if (e_txs == 2'd1)      tx_a = tx_pop_v;
      else if (e_txs == 2'd2) tx_a = konst;
      else if (e_txs == 2'd3) tx_a = 8'hFF;
    end
  end

  reg [3:0] g;  // group
  reg [7:0] tx_n;  // next
  always @* begin  // combinational
    if (e_dir) begin
      g    = (e_wl == 3'd1) ? {3'd0, tx_a[7]} : (e_wl == 3'd2) ? {2'd0, tx_a[7:6]} : tx_a[7:4];
      tx_n = tx_a << e_wl;
    end else begin
      g    = (e_wl == 3'd1) ? {3'd0, tx_a[0]} : (e_wl == 3'd2) ? {2'd0, tx_a[1:0]} : tx_a[3:0];
      tx_n = tx_a >> e_wl;
    end
    if (!e_shift) tx_n = tx_a;
  end

  wire [7:0] keep = ew[7:0] & ~ew[15:8];  // keep
  reg [7:0] o_n, oe_n;  // next
  integer j;
  always @* begin  // combinational
    o_n  = (ew[7:0] & ~keep) | (pout & keep);
    oe_n = (ew[15:8] & ~keep) | (poe & keep);
    if (e_shift) begin
      if (e_wl == 3'd1) begin
        if (od_data) begin
          o_n[data_base]  = 1'b0;
          oe_n[data_base] = ew[8 + data_base] & ~g[0];
        end else begin
          o_n[data_base]  = g[0];
        end
      end else begin
        for (j = 0; j < 4; j = j + 1)
          if (j < e_wl) o_n[(data_base + j) & 7] = g[j];
      end
    end
  end

  wire [15:0] div_m1 = (tick_div == 16'd0) ? 16'd0 : (tick_div - 16'd1);  // divider
  wire [7:0]  imm_m1 = (e_imm == 8'd0) ? 8'd0 : (e_imm - 8'd1);  // immediate

  // -------------------------------------------------------------- registers
  always @(posedge clk or negedge rst_n) begin  // sequential
    if (!rst_n) begin  // reset
      tick_div <= 16'd1; pincfg <= 16'd0; idle_out <= 8'd0; idle_oe <= 8'd0; konst <= 8'd0;  // divider
      running <= 1'b0; done <= 1'b0; pc <= 5'd0; cw <= 48'd0;  // active
      tick_cnt <= 16'd0; hold_cnt <= 8'd0; iter <= 5'd0; tz <= 1'b1;  // timer
      tx_sh <= 8'd0; rx_sh <= 8'd0; last_bit <= 1'b0;  // transmit
      pout <= 8'd0; poe <= 8'd0; pin_m <= 8'hFF; pin_s <= 8'hFF; pin_sp <= 8'hFF;  // output
      fl_ev0 <= 1'b0; fl_ev1 <= 1'b0; ev0cfg <= 10'd0; ev1cfg <= 10'd0;  // event
      tmr <= 16'd0; cap <= 16'd0;  // timer
      tx_underrun <= 1'b0; rx_overrun <= 1'b0; tx_overflow <= 1'b0;  // flag
      txw <= 0; txr <= 0; rxw <= 0; rxr <= 0; txc <= 0; rxc <= 0;  // pointer
    end else begin
      pin_m <= pin_in_raw; pin_s <= pin_m; pin_sp <= pin_s;  // sync
      // CAPTURE (word bit 47): latch the timer and restart it; otherwise it counts clocks (saturating)
      tmr <= (enter & ew[47]) ? 16'd0 : ((tmr == 16'hFFFF) ? tmr : tmr + 16'd1);  // timer
      if (enter & ew[47]) cap <= tmr;  // capture

      // event flags: clear (entry EVCLR or taken cond) then set (set wins)
      begin : evblk
        reg c_st, c_sp;
        c_st = take_ev0 | (enter & ew[45]);
        c_sp = take_ev1 | (enter & ew[46]);
        fl_ev0 <= (fl_ev0 & ~c_st) | set_ev0;  // event
        fl_ev1 <= (fl_ev1 & ~c_sp) | set_ev1;  // event
      end

      if (w_div)   tick_div <= wdata[15:0];
      if (w_cfg)   pincfg   <= wdata[15:0];
      if (w_idle)  begin idle_out <= wdata[7:0]; idle_oe <= wdata[15:8]; end
      if (w_const) konst <= wdata[7:0];  // constant
      if (we & is_csr & (addr[4:0] == 5'd8)) ev0cfg <= wdata[9:0];  // detector
      if (we & is_csr & (addr[4:0] == 5'd9)) ev1cfg <= wdata[9:0];  // detector

      if (c_abort) begin
        running <= 1'b0; done <= 1'b0; pout <= idle_out; poe <= idle_oe;  // active
      end else begin
        if (c_idle & ~running) begin pout <= idle_out; poe <= idle_oe; end
        if (c_clear) done <= 1'b0;
        if (running & ~step_end) begin
          if (tick_cnt != 16'd0) begin
            tick_cnt <= tick_cnt - 16'd1;
            tz       <= (tick_cnt == 16'd1) & (hold_cnt == 8'd0);  // zero
          end else begin
            hold_cnt <= hold_cnt - 8'd1; tick_cnt <= div_m1;  // hold
            tz       <= (div_m1 == 16'd0) & (hold_cnt == 8'd1);  // zero
          end
        end
        rx_sh <= rx_n;  // receive
        if (halt_now) begin running <= 1'b0; done <= 1'b1; end
        if (enter) begin
          running <= 1'b1; done <= 1'b0;  // active
          pc <= enter_pc; cw <= ew;  // counter
          tx_sh <= tx_n;  // transmit
          iter <= e_iload ? e_imm[4:0] : (e_idec ? iter - 5'd1 : iter);  // loop
          if (e_shift) last_bit <= g[0];
          pout <= o_n; poe <= oe_n;  // output
          hold_cnt <= e_hold ? imm_m1 : 8'd0;  // hold
          tick_cnt <= e_hold ? div_m1 : 16'd0;  // timer
          tz       <= e_hold ? ((div_m1 == 16'd0) & (imm_m1 == 8'd0)) : 1'b1;  // zero
        end
      end

      if (c_flush) begin
        txw <= 0; txr <= 0; txc <= 0; rxw <= 0; rxr <= 0; rxc <= 0;  // pointer
      end else begin
        if (w_tx & (txc != 3'd4)) begin txw <= txw + 2'd1; end
        if (pop_ok) txr <= txr + 2'd1;
        txc <= txc + ((w_tx & (txc != 3'd4)) ? 3'd1 : 3'd0) - (pop_ok ? 3'd1 : 3'd0);  // count
        if (rx_push_ok) begin rxw <= rxw + 2'd1; end
        if (r_rx & (rxc != 3'd0)) rxr <= rxr + 2'd1;
        rxc <= rxc + (rx_push_ok ? 3'd1 : 3'd0) - ((r_rx & (rxc != 3'd0)) ? 3'd1 : 3'd0);  // count
      end

      if (c_clear) begin tx_underrun <= 1'b0; rx_overrun <= 1'b0; tx_overflow <= 1'b0; end
      else begin
        if (pop_und)                  tx_underrun <= 1'b1;
        if (rx_push_ovf)              rx_overrun  <= 1'b1;
        if (w_tx & (txc == 3'd4))     tx_overflow <= 1'b1;
      end
    end
  end
  // ------------------------------------------------------------- tables
`ifdef FPGA
  always @(posedge clk) begin  // ungated
    if (we & is_lo) mlo[addr[4:0]] <= wdata;
    if (we & is_hi) mhi[addr[4:0]] <= wdata[15:0];
  end
`else
  genvar gk;  // generate
  generate  // generate
    for (gk = 0; gk < 32; gk = gk + 1) begin : g_tab
      wire g_mlo;  // gated
      clkgate u_mlo (.clk(clk), .en(we & is_lo & (addr[4:0] == gk)), .te(1'b0), .gclk(g_mlo));  // gate
      reg [31:0] q_mlo;  // entry
      always @(posedge g_mlo) q_mlo <= wdata;  // write
      assign mlo[gk] = q_mlo;  // read
      wire g_mhi;  // gated
      clkgate u_mhi (.clk(clk), .en(we & is_hi & (addr[4:0] == gk)), .te(1'b0), .gclk(g_mhi));  // gate
      reg [15:0] q_mhi;  // entry
      always @(posedge g_mhi) q_mhi <= wdata[15:0];  // write
      assign mhi[gk] = q_mhi;  // read
    end
  endgenerate  // generate
`endif

endmodule
`default_nettype wire
