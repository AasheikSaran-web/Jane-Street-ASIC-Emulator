// SPDX-License-Identifier: Apache-2.0
// Protocol emulator ASIC - top level (Tiny Tapeout IHP sg13g2 / CMOS5L).
//
//   ui_in[3:0]  host nibble in      ui_in[4]  host valid in
//   uo_out[3:0] host nibble out     uo_out[4] host resp_valid
//   Lane-capable pins (14): uio[7:0] (bidir), ui_in[7:5] (in only),
//   uo_out[7:5] (out only), routed to 3 lanes x 4 pins by a software
//   programmable crossbar (registers 0xC0/0xC1).
//
// Register map (12-bit word addresses, 32-bit data):
//   0x000-0x03F lane 0   0x040-0x07F lane 1   0x080-0x0BF lane 2
//   0x0C0 PINMAP0 (phys 0..7, 4 bits each)  0x0C1 PINMAP1 (phys 8..13)
//   0x0C2 ID (read only)  0x0C3 scratch  0x0C4 SERV run  0x0C5/0x0C6 wide-lane pad map
//   0x0C8-0x0CF mailbox   0x200-0x27F wide lane X
//   0x0D0-0x0D4 CRC engine, 0x300-0x305 line receiver
`default_nettype none

module tt_um_protoemu (  // module
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,  // clock
    input  wire       rst_n  // reset
);
  // ------------------------------------------------------------- reset tree
  wire [9:0] rl;  // leaf resets
  rst_tree #(.N(10)) u_rst (.clk(clk), .rst_n(rst_n), .leaf(rl));  // tree
  // leaf use: 0 host, 1 stage, 2 system, 3..5 lanes, 6 wide, 7 receiver, 8 crc, 9 serv

  // ------------------------------------------------------------- host + bus
  wire [3:0]  h_nib;
  wire        h_val;
  wire        h_we, h_re;  // host
  wire [11:0] h_addr;  // host
  wire [31:0] h_wdata;  // host
  wire        s_we, s_re;  // serv
  wire [11:0] s_addr;  // serv
  wire [31:0] s_wdata;  // serv
  reg  [31:0] bus_rdata;  // readback
  reg         serv_run;  // run
  reg  [31:0] mbox [0:7];  // mailbox
  integer mi;

  host_if u_host (  // instance
      .clk(clk), .rst_n(rl[0]),
      .nib_in(ui_in[3:0]), .valid_in(ui_in[4]),
      .nib_out(h_nib), .valid_out(h_val),
      .bus_we(h_we), .bus_re(h_re), .bus_addr(h_addr),
      .bus_wdata(h_wdata), .bus_rdata(bus_rdata));

  // host has priority; SERV (on-chip generator) uses the idle cycles
  wire h_act = h_we | h_re;  // host
  wire [11:0] n_addr = h_act ? h_addr : s_addr;  // address
  wire        n_we   = h_we | s_we;  // write
  wire        n_re   = h_re | s_re;  // read
  reg         bus_we, bus_re;  // stage
  reg  [11:0] bus_addr;  // stage
  reg  [31:0] bus_wdata;  // stage
  (* keep *) reg [2:0]  ln_wc, ln_wd, ln_wf, ln_wi, ln_wt, ln_rr;  // lane strobes
  (* keep *) reg [15:0] ln_e0, ln_e1, ln_e2;  // lane table writes
  wire [20:0] ln_rs0, ln_rs1, ln_rs2;  // lane read selects
  (* keep *) reg        lx_we, lx_re, lr_we, lr_re;  // strobes
  wire [6:0]  lx_a;  // address
  wire [3:0]  lr_a;  // address
  (* keep *) reg        cr_wv, cr_wd, cr_wp, cr_wc, cr_rv, cr_rs, cr_rp, cr_rc;  // crc strobes
  reg  [2:0]  rsel;  // read select
  wire [2:0] lb;  // lane block
  wire [2:0] lcs = {(n_addr[5:4] == 2'b00), (n_addr[5:4] == 2'b00), (n_addr[5:4] == 2'b00)};  // csr
  assign lb = {n_addr[11:6] == 6'd2, n_addr[11:6] == 6'd1, n_addr[11:6] == 6'd0};  // block
  wire [2:0] lwe = {3{n_we}} & lb;  // write
  wire [2:0] lre = {3{n_re}} & lb;  // read
  wire [15:0] ent_d;  // decode
  genvar ek;
  generate
    for (ek = 0; ek < 16; ek = ek + 1) begin : g_ent
      assign ent_d[ek] = (n_addr[5:4] == 2'b01) & (n_addr[3:0] == ek);  // entry
    end
  endgenerate
  wire [4:0] csr_d;  // decode
  genvar ck;
  generate
    for (ck = 0; ck < 5; ck = ck + 1) begin : g_csr
      assign csr_d[ck] = (n_addr[5:4] != 2'b01) & (n_addr[3:0] == ck);  // csr
    end
  endgenerate
  wire [20:0] rs_d = {csr_d, ent_d};  // one-hot read
  rep_reg #(.W(21)) u_rs0 (.clk(clk), .rst_n(rl[1]), .en(1'b1), .d(rs_d), .q(ln_rs0));  // replica
  rep_reg #(.W(21)) u_rs1 (.clk(clk), .rst_n(rl[1]), .en(1'b1), .d(rs_d), .q(ln_rs1));  // replica
  rep_reg #(.W(21)) u_rs2 (.clk(clk), .rst_n(rl[1]), .en(1'b1), .d(rs_d), .q(ln_rs2));  // replica
  rep_reg #(.W(7)) u_lxa (.clk(clk), .rst_n(rl[1]), .en(1'b1), .d(n_addr[6:0]), .q(lx_a));  // replica
  rep_reg #(.W(4)) u_lra (.clk(clk), .rst_n(rl[1]), .en(1'b1), .d(n_addr[3:0]), .q(lr_a));  // replica
  always @(posedge clk or negedge rl[1]) begin  // sequential
    if (!rl[1]) begin
      bus_we <= 1'b0; bus_re <= 1'b0; bus_addr <= 12'd0; bus_wdata <= 32'd0;  // stage
      ln_wc <= 3'd0; ln_wd <= 3'd0; ln_wf <= 3'd0; ln_wi <= 3'd0; ln_wt <= 3'd0; ln_rr <= 3'd0;  // stage
      ln_e0 <= 16'd0; ln_e1 <= 16'd0; ln_e2 <= 16'd0;  // stage
      lx_we <= 1'b0; lx_re <= 1'b0; lr_we <= 1'b0; lr_re <= 1'b0;  // stage
      rsel <= 3'd7;  // stage
      cr_wv <= 1'b0; cr_wd <= 1'b0; cr_wp <= 1'b0; cr_wc <= 1'b0; cr_rv <= 1'b0; cr_rs <= 1'b0; cr_rp <= 1'b0; cr_rc <= 1'b0;  // stage
    end else begin
      bus_we    <= n_we;  // write
      bus_re    <= n_re;  // read
      bus_addr  <= n_addr;  // address
      bus_wdata <= h_we ? h_wdata : s_wdata;  // data
      ln_wc <= lwe & lcs & {3{n_addr[3:0] == 4'd0}};  // control
      ln_wd <= lwe & lcs & {3{n_addr[3:0] == 4'd1}};  // divider
      ln_wf <= lwe & lcs & {3{n_addr[3:0] == 4'd2}};  // config
      ln_wi <= lwe & lcs & {3{n_addr[3:0] == 4'd3}};  // idle
      ln_wt <= lwe & lcs & {3{n_addr[3:0] == 4'd4}};  // push
      ln_rr <= lre & lcs & {3{n_addr[3:0] == 4'd4}};  // pop
      ln_e0 <= {16{lwe[0]}} & ent_d; ln_e1 <= {16{lwe[1]}} & ent_d; ln_e2 <= {16{lwe[2]}} & ent_d;  // table
      lx_we <= n_we & (n_addr[11:7] == 5'd4); lx_re <= n_re & (n_addr[11:7] == 5'd4);  // wide
      lr_we <= n_we & (n_addr[11:4] == 8'h30); lr_re <= n_re & (n_addr[11:4] == 8'h30);  // receiver
      cr_wv <= n_we & (n_addr == 12'h0D0); cr_wd <= n_we & (n_addr == 12'h0D1);  // crc
      cr_wp <= n_we & (n_addr == 12'h0D3); cr_wc <= n_we & (n_addr == 12'h0D4);  // crc
      cr_rv <= (n_addr == 12'h0D0); cr_rs <= (n_addr == 12'h0D2); cr_rp <= (n_addr == 12'h0D3); cr_rc <= (n_addr == 12'h0D4);  // crc
      rsel  <= (bus_addr[11:6] < 6'd3) ? bus_addr[8:6] :  // lanes
               (bus_addr[11:6] == 6'd3) ? 3'd3 :  // system
               (bus_addr[11:4] == 8'h30) ? 3'd4 :  // receiver
               (bus_addr[11:7] == 5'd4)  ? 3'd5 : 3'd7;  // wide
    end
  end

  serv_host u_serv (.clk(clk), .rst_n(rl[9]), .run(serv_run), .grant(~h_act),  // instance
                    .req_we(s_we), .req_re(s_re), .req_addr(s_addr),
                    .req_wdata(s_wdata), .bus_rdata(bus_rdata));

  // --------------------------------------------------------------- crossbar
  reg [31:0] pinmap0;  // map
  reg [23:0] pinmap1;  // map
  reg [31:0] scratch;  // scratch
  reg [31:0] pmx0;          // wide-lane pad map: 4 bits per pad (0 = none, 1..8 = lane X pin)
  reg [23:0] pmx1;  // map
  wire [55:0] pmx = {pmx1, pmx0};  // map
  wire [55:0] pm = {pinmap1, pinmap0};  // map

  wire sys_blk = (bus_addr[11:6] == 6'd3);  // system
  wire w_pm0 = bus_we & sys_blk & (bus_addr[5:0] == 6'd0);  // map
  wire w_pm1 = bus_we & sys_blk & (bus_addr[5:0] == 6'd1);  // map
  wire w_scr = bus_we & sys_blk & (bus_addr[5:0] == 6'd3);  // scratch
  wire w_srv = bus_we & sys_blk & (bus_addr[5:0] == 6'd4);  // run
  wire w_pmx0 = bus_we & sys_blk & (bus_addr[5:0] == 6'd5);  // map
  wire w_pmx1 = bus_we & sys_blk & (bus_addr[5:0] == 6'd6);  // map
  wire w_mbx = bus_we & sys_blk & (bus_addr[5:3] == 3'd1);   // 0xC8..0xCF

  // reset default: lane0 -> uio[3:0], lane1 -> uio[7:4],
  // lane2 p0/p1 -> uo_out[5]/uo_out[6], p2/p3 <- ui_in[5]/ui_in[6]
  // value = lane*4 + pin + 1 (0 = unused)
  localparam [31:0] PM0_DEF = {4'd8, 4'd7, 4'd6, 4'd5, 4'd4, 4'd3, 4'd2, 4'd1};  // constant
  // PM1 nibbles (phys 8..13): 8=ui5<-lane2.p2(11), 9=ui6<-lane2.p3(12),
  // 10=ui7 unused, 11=uo5<-lane2.p0(9), 12=uo6<-lane2.p1(10), 13 unused.
  localparam [23:0] PM1_DEF = {4'd0, 4'd10, 4'd9, 4'd0, 4'd12, 4'd11};  // constant

  always @(posedge clk or negedge rl[2]) begin  // sequential
    if (!rl[2]) begin  // reset
      pinmap0 <= PM0_DEF;  // map
      pinmap1 <= PM1_DEF;  // map
      scratch <= 32'd0;  // scratch
      pmx0 <= 32'd0; pmx1 <= 24'd0;  // map
      serv_run <= 1'b0;  // run
      for (mi = 0; mi < 8; mi = mi + 1) mbox[mi] <= 32'd0;
    end else begin
      if (w_srv) serv_run <= bus_wdata[0];
      if (w_pmx0) pmx0 <= bus_wdata;
      if (w_pmx1) pmx1 <= bus_wdata[23:0];
      if (w_mbx) mbox[bus_addr[2:0]] <= bus_wdata;
      if (w_pm0) pinmap0 <= bus_wdata;
      if (w_pm1) pinmap1 <= bus_wdata[23:0];
      if (w_scr) scratch <= bus_wdata;
    end
  end

  // lane pin vectors, index = lane*4 + pin
  wire [11:0] lane_out, lane_oe;  // outputs
  wire [7:0]  lx_out, lx_oe;  // outputs
  reg  [7:0]  lx_in;  // inputs
  reg  [11:0] lane_in;  // inputs
  reg  [13:0] phys_out, phys_oe;  // pads
  wire [13:0] phys_in;  // pads
  wire lrx_cv, lrx_cb, lrx_cz;  // feed
  wire lrx_ro, lrx_re;  // reply
  wire [3:0] lrx_sr;  // select

  assign phys_in = {phys_out[13:11], ui_in[7:5], uio_in};  // pads

  integer k, s;
  always @* begin  // combinational
    for (k = 0; k < 14; k = k + 1) begin
      phys_out[k] = 1'b0;
      phys_oe[k]  = 1'b0;
      for (s = 0; s < 12; s = s + 1) begin
        if (pm[4*k +: 4] == s + 1) begin
          phys_out[k] = phys_out[k] | lane_out[s];
          phys_oe[k]  = phys_oe[k]  | lane_oe[s];
        end
      end
      for (s = 0; s < 8; s = s + 1) begin
        if (pmx[4*k +: 4] == s + 1) begin
          phys_out[k] = phys_out[k] | lx_out[s];
          phys_oe[k]  = phys_oe[k]  | lx_oe[s];
        end
      end
      if (lrx_sr == k) begin
        phys_out[k] = phys_out[k] | lrx_ro;
        phys_oe[k]  = phys_oe[k]  | lrx_re;
      end
    end
    for (s = 0; s < 12; s = s + 1) begin
      lane_in[s] = 1'b1;
    end
    // lane pin readback: OR of mapped physical inputs, 1 if unmapped
    for (s = 0; s < 12; s = s + 1) begin : rb
      reg any, val;
      any = 1'b0; val = 1'b0;
      for (k = 0; k < 14; k = k + 1) begin
        if (pm[4*k +: 4] == s + 1) begin
          any = 1'b1;
          val = val | phys_in[k];
        end
      end
      lane_in[s] = any ? val : 1'b1;
    end
    for (s = 0; s < 8; s = s + 1) begin : rbx
      reg anyx, valx;
      anyx = 1'b0; valx = 1'b0;
      for (k = 0; k < 14; k = k + 1) begin
        if (pmx[4*k +: 4] == s + 1) begin
          anyx = 1'b1;
          valx = valx | phys_in[k];
        end
      end
      lx_in[s] = anyx ? valx : 1'b1;
    end
  end

  assign uio_out = phys_out[7:0];
  assign uio_oe  = phys_oe[7:0];
  assign uo_out  = {phys_out[13:11], h_val, h_nib};

  // ------------------------------------------------------------------ lanes
  wire [31:0] l_rdata [0:2];  // readback
  genvar gi;  // generate
  generate  // generate
    for (gi = 0; gi < 3; gi = gi + 1) begin : g_lane
      lane_core u_lane (  // instance
          .clk(clk), .rst_n(rl[3 + gi]),
          .w_ctrl(ln_wc[gi]), .w_div(ln_wd[gi]), .w_cfg(ln_wf[gi]), .w_idle(ln_wi[gi]),
          .w_tx(ln_wt[gi]), .r_rx(ln_rr[gi]),
          .ent(gi == 0 ? ln_e0 : (gi == 1 ? ln_e1 : ln_e2)),
          .rs(gi == 0 ? ln_rs0 : (gi == 1 ? ln_rs1 : ln_rs2)), .wdata(bus_wdata),
          .rdata(l_rdata[gi]),
          .pin_in_raw(lane_in[4*gi +: 4]),
          .pin_out(lane_out[4*gi +: 4]),
          .pin_oe(lane_oe[4*gi +: 4]));
    end
  endgenerate  // generate

  // -------------------------------------------------------------------- CRC
  wire [31:0] crc_rdata;  // readback
  crc_engine u_crc (.clk(clk), .rst_n(rl[8]), .w_val(cr_wv), .w_data(cr_wd), .w_poly(cr_wp), .w_cfg(cr_wc),  // instance
                 .r_val(cr_rv), .r_sts(cr_rs), .r_poly(cr_rp), .r_cfg(cr_rc),
                 .wdata(bus_wdata), .fv(lrx_cv), .fbit(lrx_cb), .zero(lrx_cz), .rdata(crc_rdata));

  // ------------------------------------------------------------ wide lane
  wire [31:0] lx_rdata;  // readback
  lanex u_lx (.clk(clk), .rst_n(rl[6]), .we(lx_we), .re(lx_re),  // instance
              .addr(lx_a), .wdata(bus_wdata), .rdata(lx_rdata),
              .pin_in_raw(lx_in), .pin_out(lx_out), .pin_oe(lx_oe));

  // ------------------------------------------------------------ line receiver
  wire [31:0] lrx_rdata;  // readback
  wire [3:0]  lrx_sa, lrx_sb;  // select
  linerx u_lrx (.clk(clk), .rst_n(rl[7]), .we(lr_we), .re(lr_re),  // instance
                .addr(lr_a), .wdata(bus_wdata), .rdata(lrx_rdata),
                .a_in((lrx_sa < 4'd14) ? phys_in[lrx_sa] : 1'b0),
                .b_in((lrx_sb < 4'd14) ? phys_in[lrx_sb] : 1'b0),
                .crc_zero(lrx_cz), .crc_v(lrx_cv), .crc_b(lrx_cb), .rep_out(lrx_ro), .rep_oe(lrx_re),
                .sel_a(lrx_sa), .sel_b(lrx_sb), .sel_r(lrx_sr));

  // ------------------------------------------------------------ read mux
  reg [31:0] sys_rd;  // system
  always @* begin  // combinational
    case (bus_addr[5:0])  // select
      6'd0:  sys_rd = pinmap0;
      6'd1:  sys_rd = {8'd0, pinmap1};
      6'd2:  sys_rd = 32'h50454D31;          // "PEM1"
      6'd3:  sys_rd = scratch;
      6'd4:  sys_rd = {31'd0, serv_run};
      6'd5:  sys_rd = pmx0;
      6'd6:  sys_rd = {8'd0, pmx1};
      6'd8, 6'd9, 6'd10, 6'd11, 6'd12, 6'd13, 6'd14, 6'd15: sys_rd = mbox[bus_addr[2:0]];
      default: sys_rd = crc_rdata;           // 0xD0..0xD2 live here
    endcase
  end

  reg [31:0] q_l0, q_l1, q_l2, q_lx, q_lr, q_sys;  // registered
  always @(posedge clk) begin  // sequential
    q_l0 <= l_rdata[0]; q_l1 <= l_rdata[1]; q_l2 <= l_rdata[2];  // registered
    q_lx <= lx_rdata; q_lr <= lrx_rdata; q_sys <= sys_rd;  // registered
  end

  always @* begin  // combinational
    case (rsel)  // select
      3'd0: bus_rdata = q_l0;
      3'd1: bus_rdata = q_l1;
      3'd2: bus_rdata = q_l2;
      3'd3: bus_rdata = q_sys;
      3'd4: bus_rdata = q_lr;
      3'd5: bus_rdata = q_lx;
      default: bus_rdata = 32'd0;  // fallback
    endcase
  end

  wire _unused = &{ena, 1'b0};
endmodule
`default_nettype wire
