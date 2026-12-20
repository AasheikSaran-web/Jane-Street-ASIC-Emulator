// SPDX-License-Identifier: Apache-2.0
// Horizontal-microcode protocol lane.
//
// 16 steps x 32 bits. Every bit of a step drives one control signal
// directly (no opcode, no decoder). See docs/lane_spec.md for the exact,
// cycle-accurate semantics; tools/lane_model.py is the executable golden
// model of the same semantics.
//
// Step word:
//   [3:0]   PIN_OUT   level for each of 4 lane pins
//   [7:4]   PIN_OE    1=drive, 0=release (Z); OUT=1,OE=0 means KEEP
//   [8]     SHIFT_EN  TX: shift out onto the data pin at step start
//   [10]    SAMPLE_EN RX: shift in the sample pin at step end (both set =
//                     full duplex)
//   [9]     SHIFT_DIR 0=LSB first, 1=MSB first
//   [11]    HOLD_LOAD hold the step IMM lane-ticks (else 1 clock)
//   [12]    ITER_LOAD iter <= IMM[3:0] (also clears parity)
//   [13]    ITER_DEC  iter <= iter-1
//           ITER_LOAD+ITER_DEC together = PARITY SLOT: drive the data pin
//           with parity (^PAR_ODD) at start; with SAMPLE_EN the sample is
//           folded into parity at the end (RX parity check) and NOT shifted
//           into the RX register; iter/parity otherwise untouched.
//   [17:14] COND      branch condition (see below)
//   [21:18] ADDR      branch target
//   [29:22] IMM
//   [30]    TX_POP    load TX shifter from TX FIFO (0xFF + underrun if empty)
//   [31]    RX_PUSH   push RX shifter into RX FIFO at step end
//
// COND: 0 never, 1 always, 2 iter!=0, 3 iter==0, 4-7 pin[n] high,
//       8-11 pin[n] low, 12 TX FIFO not empty, 13 sample-pin readback !=
//       last driven data bit (contention check; the sample pin may be the data
//       pin itself or a separate input pin), 14 parity==1,
//       15 HALT.
`default_nettype none

module lane_core (  // module
    input  wire        clk,  // clock
    input  wire        rst_n,  // reset
    input  wire        w_ctrl,  // write
    input  wire        w_div,  // write
    input  wire        w_cfg,  // write
    input  wire        w_idle,  // write
    input  wire        w_tx,  // write
    input  wire        r_rx,  // read
    input  wire [15:0] ent,  // table write
    input  wire [20:0] rs,  // read select
    input  wire [31:0] wdata,  // data
    output reg  [31:0] rdata,  // readback
    // pins
    input  wire [3:0]  pin_in_raw,  // pads
    output wire [3:0]  pin_out,  // drive
    output wire [3:0]  pin_oe  // enable
);

  // ---------------------------------------------------------------- state
`ifdef FPGA
  reg  [31:0] mem [0:15];  // table
`else
  wire [31:0] mem [0:15];  // table
`endif
  reg [15:0] tick_div;  // divider
  reg [15:0] pincfg;     // [1:0] data pin [3:2] sample pin [5:4] comp pin
                         // [6] comp_en [7] par_odd [8] od_data
  reg [3:0]  idle_out, idle_oe;  // idle

  reg        running, done;  // active
  reg [3:0]  pc;  // counter
  reg [15:0] tick_cnt;  // timer
  reg [7:0]  hold_cnt;  // hold
  reg [3:0]  iter;  // loop
  reg [7:0]  tx_sh, rx_sh;  // transmit
  reg        par, last_bit;  // parity
  reg [3:0]  pout, poe;  // output
  reg [3:0]  pin_m, pin_s;  // sync

  reg        tx_underrun, rx_overrun, tx_overflow;  // flag

  // FIFOs (4 deep)
  reg [7:0]  txf [0:3];  // fifo
  reg [7:0]  rxf [0:3];  // fifo
  reg [1:0]  txw, txr, rxw, rxr;  // pointer
  reg [2:0]  txc, rxc;  // count

  assign pin_out = pout;  // drive
  assign pin_oe  = poe;  // enable

  wire [1:0] data_pin   = pincfg[1:0];  // data
  wire [1:0] sample_pin = pincfg[3:2];  // sample
  wire [1:0] comp_pin   = pincfg[5:4];  // complement
  wire       comp_en    = pincfg[6];  // complement
  wire       par_odd    = pincfg[7];  // parity
  wire       od_data    = pincfg[8];  // drain

  // --------------------------------------------------------- bus decoding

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
    status_w[19:16] = pc;
  end

  integer ri;  // index
  always @* begin  // combinational
    rdata = ({32{rs[16]}} & status_w) | ({32{rs[17]}} & {16'b0, tick_div})
          | ({32{rs[18]}} & {16'b0, pincfg}) | ({32{rs[19]}} & {24'b0, idle_oe, idle_out})
          | ({32{rs[20]}} & ((rxc != 0) ? {24'b0, rxf[rxr]} : 32'b0));
    for (ri = 0; ri < 16; ri = ri + 1) rdata = rdata | ({32{rs[ri]}} & mem[ri]);
  end

  // ------------------------------------------------------- current step
  reg  [31:0] cw;  // current
  reg         tz;  // zero
  wire        hit_c = ent[pc];  // current hit
  wire        hit_e = ent[enter_pc];  // entry hit
  wire        x_shift  = cw[8];  // shift
  wire        x_dir    = cw[9];  // direction
  wire        x_samp   = cw[10];  // sample
  wire [3:0]  x_cond   = cw[17:14];  // condition
  wire [3:0]  x_addr   = cw[21:18];  // target
  wire        x_push   = cw[31];  // push
  wire        x_ps     = cw[12] & cw[13];  // parity

  wire step_end = running & tz;  // boundary

  reg cond_true;  // branch
  always @* begin  // combinational
    case (x_cond)  // select
      4'd0:  cond_true = 1'b0;
      4'd1:  cond_true = 1'b1;
      4'd2:  cond_true = (iter != 4'd0);
      4'd3:  cond_true = (iter == 4'd0);
      4'd4, 4'd5, 4'd6, 4'd7:     cond_true = pin_s[x_cond[1:0]];
      4'd8, 4'd9, 4'd10, 4'd11:   cond_true = ~pin_s[x_cond[1:0]];
      4'd12: cond_true = (txc != 3'd0);
      4'd13: cond_true = (pin_s[sample_pin] != last_bit);
      4'd14: cond_true = par;
      default: cond_true = 1'b0;  // fallback
    endcase
  end

  wire halt_now = step_end & (x_cond == 4'd15);  // halt
  wire [3:0] nxt_pc = cond_true ? x_addr : (pc + 4'd1);  // next

  wire start_now = c_start & ~running & ~c_abort;  // start
  wire enter     = start_now | (step_end & ~halt_now & ~c_abort);  // entry
  wire [3:0] enter_pc = start_now ? 4'd0 : nxt_pc;  // target
  wire [31:0] ew = mem[enter_pc];  // entry

  // ------------------------------------------------- exit-side actions
  wire samp_val   = pin_s[sample_pin];  // sample
  wire do_rx      = step_end & x_samp & ~x_ps;  // receive
  wire [7:0] rx_n = do_rx ? (x_dir ? {rx_sh[6:0], samp_val}  // next
                                    : {samp_val, rx_sh[7:1]}) : rx_sh;
  wire par_exit   = par ^ (step_end & x_samp & samp_val);  // parity
  wire rx_push_ok = step_end & x_push & (rxc != 3'd4);  // push
  wire rx_push_ovf= step_end & x_push & (rxc == 3'd4);  // overflow

  // ------------------------------------------------- entry-side actions
  wire        e_pop    = ew[30];  // pop
  wire        e_shift  = ew[8];  // shift
  wire        e_samp   = ew[10];  // entry
  wire        e_dir    = ew[9];  // direction
  wire        e_iload  = ew[12];  // load
  wire        e_idec   = ew[13];  // decrement
  wire [7:0]  e_imm    = ew[29:22];  // immediate
  wire        e_hold   = ew[11];  // hold

  wire        pop_ok   = enter & e_pop & (txc != 3'd0);  // pop
  wire        pop_und  = enter & e_pop & (txc == 3'd0);  // underrun
  wire [7:0]  tx_pop_v = (txc == 3'd0) ? 8'hFF : txf[txr];  // count
  wire [7:0]  tx_a     = (enter & e_pop) ? tx_pop_v : tx_sh;  // source

  wire        e_ps       = e_iload & e_idec;  // parity
  wire        e_sh       = e_shift & ~e_ps;  // shift
  wire        drive_data = e_shift | e_ps;  // drive
  wire        bit_out    = e_dir ? tx_a[7] : tx_a[0];  // bit
  wire [7:0]  tx_n       = e_sh ? (e_dir ? {tx_a[6:0], 1'b0}  // next
                                          : {1'b0, tx_a[7:1]}) : tx_a;
  wire        dbit       = e_ps ? (par_exit ^ par_odd) : bit_out;  // bit

  // KEEP: a pin written OUT=1,OE=0 (a meaningless "released but high"
  // state) keeps its previous level/enable instead.  This lets a step that
  // does not shift (e.g. a step that only changes another pin) leave the data pin as it is.
  wire [3:0] keep = ew[3:0] & ~ew[7:4];  // keep
  reg [3:0] o_n, oe_n;  // next
  always @* begin  // combinational
    o_n  = (ew[3:0] & ~keep) | (pout & keep);
    oe_n = (ew[7:4] & ~keep) | (poe  & keep);
    if (drive_data) begin
      if (od_data) begin
        o_n[data_pin]  = 1'b0;
        oe_n[data_pin] = ew[4 + data_pin] & ~dbit;
      end else begin
        o_n[data_pin]  = dbit;
      end
    end
    if (e_sh & comp_en) o_n[comp_pin] = ~dbit;
  end

  wire [15:0] div_m1  = (tick_div == 16'd0) ? 16'd0 : (tick_div - 16'd1);  // divider
  wire [7:0]  imm_m1  = (e_imm == 8'd0) ? 8'd0 : (e_imm - 8'd1);  // immediate

  // ----------------------------------------------------------- registers
  always @(posedge clk or negedge rst_n) begin  // sequential
    if (!rst_n) begin  // reset
      tick_div    <= 16'd1;  // divider
      pincfg      <= 16'd0;  // config
      idle_out    <= 4'd0;  // idle
      idle_oe     <= 4'd0;  // idle
      running     <= 1'b0;  // active
      done        <= 1'b0;  // finished
      pc          <= 4'd0;  // counter
      cw          <= 32'd0;  // current
      tz          <= 1'b1;  // zero
      tick_cnt    <= 16'd0;  // timer
      hold_cnt    <= 8'd0;  // hold
      iter        <= 4'd0;  // loop
      tx_sh       <= 8'd0;  // transmit
      rx_sh       <= 8'd0;  // receive
      par         <= 1'b0;  // parity
      last_bit    <= 1'b0;  // compare
      pout        <= 4'd0;  // output
      poe         <= 4'd0;  // enable
      pin_m       <= 4'hF;  // sync
      pin_s       <= 4'hF;  // synced
      tx_underrun <= 1'b0;  // flag
      rx_overrun  <= 1'b0;  // flag
      tx_overflow <= 1'b0;  // flag
      txw <= 0; txr <= 0; rxw <= 0; rxr <= 0; txc <= 0; rxc <= 0;  // pointer
    end else begin
      pin_m <= pin_in_raw;  // sync
      pin_s <= pin_m;  // synced

      // ---- plain register writes
      if (w_div)  tick_div <= wdata[15:0];
      if (w_cfg)  pincfg   <= wdata[15:0];
      if (w_idle) begin idle_out <= wdata[3:0]; idle_oe <= wdata[7:4]; end

      // ---- step engine
      if (c_abort) begin
        running <= 1'b0;  // active
        done    <= 1'b0;  // finished
        pout    <= idle_out;  // output
        poe     <= idle_oe;  // enable
      end else begin
        if (c_idle & ~running) begin pout <= idle_out; poe <= idle_oe; end

        if (c_clear) done <= 1'b0;

        if (running & ~step_end) begin
          if (tick_cnt != 16'd0) begin
            tick_cnt <= tick_cnt - 16'd1;
            tz       <= (tick_cnt == 16'd1) & (hold_cnt == 8'd0);  // zero
          end else begin
            hold_cnt <= hold_cnt - 8'd1;  // hold
            tick_cnt <= div_m1;  // timer
            tz       <= (div_m1 == 16'd0) & (hold_cnt == 8'd1);  // zero
          end
        end

        // exit-side state updates
        rx_sh <= rx_n;  // receive
        if (halt_now) begin running <= 1'b0; done <= 1'b1; end

        if (enter) begin
          running  <= 1'b1;  // active
          done     <= 1'b0;  // finished
          pc       <= enter_pc;  // counter
          cw       <= hit_e ? wdata : ew;  // current
          tz       <= e_hold ? ((div_m1 == 16'd0) & (imm_m1 == 8'd0)) : 1'b1;  // zero
          tx_sh    <= tx_n;  // transmit
          iter     <= e_ps ? iter : (e_iload ? e_imm[3:0] : (e_idec ? iter - 4'd1 : iter));  // loop
          par      <= e_ps ? par_exit : (e_iload ? 1'b0 : (e_sh ? (par_exit ^ bit_out) : par_exit));  // parity
          if (drive_data) last_bit <= dbit;
          pout     <= o_n;  // output
          poe      <= oe_n;  // enable
          hold_cnt <= e_hold ? imm_m1 : 8'd0;  // hold
          tick_cnt <= e_hold ? div_m1 : 16'd0;  // timer
        end else begin
          par <= par_exit;  // parity
        end
      end

      if (hit_c & ~enter) cw <= wdata;  // current

      // ---- TX FIFO (host push, lane pop)
      if (c_flush) begin
        txw <= 0; txr <= 0; txc <= 0; rxw <= 0; rxr <= 0; rxc <= 0;  // pointer
      end else begin
        if (w_tx & (txc != 3'd4)) begin
          txw      <= txw + 2'd1;  // pointer
        end
        if (pop_ok) txr <= txr + 2'd1;
        txc <= txc + ((w_tx & (txc != 3'd4)) ? 3'd1 : 3'd0)  // count
                   - (pop_ok ? 3'd1 : 3'd0);

        if (rx_push_ok) begin
          rxw      <= rxw + 2'd1;  // pointer
        end
        if (r_rx & (rxc != 3'd0)) rxr <= rxr + 2'd1;
        rxc <= rxc + (rx_push_ok ? 3'd1 : 3'd0)  // count
                   - ((r_rx & (rxc != 3'd0)) ? 3'd1 : 3'd0);
      end

      // ---- sticky flags
      if (c_clear) begin
        tx_underrun <= 1'b0; rx_overrun <= 1'b0; tx_overflow <= 1'b0;  // flag
      end else begin
        if (pop_und)                 tx_underrun <= 1'b1;
        if (rx_push_ovf)             rx_overrun  <= 1'b1;
        if (w_tx & (txc == 3'd4))    tx_overflow <= 1'b1;
      end
    end
  end

  always @(posedge clk) begin  // fifo data
    if (!c_flush && w_tx && txc != 3'd4) txf[txw] <= wdata[7:0];  // push
    if (!c_flush && rx_push_ok)          rxf[rxw] <= rx_n;  // push
  end

  // ------------------------------------------------------------- tables
`ifdef FPGA
  always @(posedge clk) begin  // ungated
    for (ri = 0; ri < 16; ri = ri + 1) if (ent[ri]) mem[ri] <= wdata;
  end
`else
  genvar gk;  // generate
  generate  // generate
    for (gk = 0; gk < 16; gk = gk + 1) begin : g_tab
      wire g_mem;  // gated
      clkgate u_mem (.clk(clk), .en(ent[gk]), .te(1'b0), .gclk(g_mem));  // gate
      reg [31:0] q_mem;  // entry
      always @(posedge g_mem) q_mem <= wdata;  // write
      assign mem[gk] = q_mem;  // read
    end
  endgenerate  // generate
`endif

endmodule

module lane (  // module
    input  wire        clk,  // clock
    input  wire        rst_n,  // reset
    input  wire        we,  // write
    input  wire        re,  // read
    input  wire [5:0]  addr,  // address
    input  wire [31:0] wdata,  // data
    output wire [31:0] rdata,  // readback
    input  wire [3:0]  pin_in_raw,  // pads
    output wire [3:0]  pin_out,  // drive
    output wire [3:0]  pin_oe  // enable
);
  wire is_csr  = (addr[5:4] == 2'b00);  // select
  wire is_imem = (addr[5:4] == 2'b01);  // select
  wire [15:0] ent;  // table write
  genvar ek;
  generate
    for (ek = 0; ek < 16; ek = ek + 1) begin : g_ent
      assign ent[ek] = we & is_imem & (addr[3:0] == ek);  // decode
    end
  endgenerate
  wire [20:0] rs;  // read select
  genvar rk;
  generate
    for (rk = 0; rk < 16; rk = rk + 1) begin : g_rs
      assign rs[rk] = is_imem & (addr[3:0] == rk);  // table
    end
    for (rk = 0; rk < 5; rk = rk + 1) begin : g_rc
      assign rs[16 + rk] = ~is_imem & (addr[3:0] == rk);  // csr
    end
  endgenerate
  lane_core u_core (  // instance
      .clk(clk), .rst_n(rst_n),
      .w_ctrl(we & is_csr & (addr[3:0] == 4'd0)), .w_div(we & is_csr & (addr[3:0] == 4'd1)),
      .w_cfg(we & is_csr & (addr[3:0] == 4'd2)), .w_idle(we & is_csr & (addr[3:0] == 4'd3)),
      .w_tx(we & is_csr & (addr[3:0] == 4'd4)), .r_rx(re & is_csr & (addr[3:0] == 4'd4)),
      .ent(ent), .rs(rs), .wdata(wdata), .rdata(rdata),
      .pin_in_raw(pin_in_raw), .pin_out(pin_out), .pin_oe(pin_oe));
endmodule
`default_nettype wire
