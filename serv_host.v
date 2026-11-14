// SPDX-License-Identifier: Apache-2.0
// SERV (bit-serial RV32I, ISC licence, Olof Kindgren) + 128 B RAM + code ROM,
// bridged to the chip's register bus.  SERV runs the on-chip protocol
// generator firmware (fw/gen.c) that expands a short descriptor into a lane's
// microcode table.
//
//   SERV address map:  0x0000_0000 ROM   0x2000_0000 RAM (128 B)
//                      0x4000_0000 + 4*A  chip register-bus word A
//
// Bus arbitration: the external host has priority.  SERV only issues a bus
// pulse in a cycle where the host is not using the bus (`grant`).
`default_nettype none

module serv_host (  // module
    input  wire        clk,  // clock
    input  wire        rst_n,  // reset
    input  wire        run,          // 0 = SERV held in reset
    input  wire        grant,        // host is not using the bus this cycle
    output wire        req_we,  // write
    output wire        req_re,  // read
    output wire [11:0] req_addr,  // address
    output wire [31:0] req_wdata,  // data
    input  wire [31:0] bus_rdata  // readback
);
  wire [31:0] ib_adr, db_adr, db_dat;  // fetch
  wire [3:0]  db_sel;
  wire        ib_cyc, db_we, db_cyc;
  reg  [31:0] ib_rdt, db_rdt;
  reg         ib_ack, db_ack;  // ack

  wire [31:0] rom_i, rom_d;  // code
  serv_rom u_rom_i (.addr(ib_adr[11:2]), .data(rom_i));  // instance
  serv_rom u_rom_d (.addr(db_adr[11:2]), .data(rom_d));  // instance

  reg [31:0] ram [0:31];
  wire d_mmio = (db_adr[31:28] == 4'h4);  // select
  wire d_ram  = (db_adr[31:28] == 4'h2);  // select
  wire pulse  = db_cyc & ~db_ack & (d_mmio ? grant : 1'b1);  // request

  assign req_we    = pulse & d_mmio &  db_we;  // write
  assign req_re    = pulse & d_mmio & ~db_we;  // read
  assign req_addr  = db_adr[13:2];  // address
  assign req_wdata = db_dat;  // data

  wire [31:0] ram_q = ram[db_adr[6:2]];  // read
  integer b;
  always @(posedge clk) begin  // sequential
    if (pulse & d_ram & db_we) begin
      for (b = 0; b < 4; b = b + 1)
        if (db_sel[b]) ram[db_adr[6:2]][8*b +: 8] <= db_dat[8*b +: 8];
    end
  end

  always @(posedge clk) begin  // sequential
    if (!rst_n || !run) begin
      ib_ack <= 1'b0; db_ack <= 1'b0; ib_rdt <= 32'd0; db_rdt <= 32'd0;  // ack
    end else begin
      ib_ack <= ib_cyc & ~ib_ack;  // ack
      ib_rdt <= rom_i;
      db_ack <= pulse;  // ack
      db_rdt <= d_mmio ? bus_rdata : (d_ram ? ram_q : rom_d);
    end
  end

  serv_rf_top #(.WITH_CSR(0), .RESET_STRATEGY("MINI"), .PRE_REGISTER(1)) u_serv (  // instance
      .clk(clk), .i_rst(~rst_n | ~run), .i_timer_irq(1'b0),
      .o_ibus_adr(ib_adr), .o_ibus_cyc(ib_cyc), .i_ibus_rdt(ib_rdt), .i_ibus_ack(ib_ack),
      .o_dbus_adr(db_adr), .o_dbus_dat(db_dat), .o_dbus_sel(db_sel), .o_dbus_we(db_we),
      .o_dbus_cyc(db_cyc), .i_dbus_rdt(db_rdt), .i_dbus_ack(db_ack),
      .o_ext_rs1(), .o_ext_rs2(), .o_ext_funct3(), .i_ext_rd(32'd0), .i_ext_ready(1'b0),
      .o_mdu_valid());
endmodule
`default_nettype wire
