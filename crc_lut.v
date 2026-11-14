// SPDX-License-Identifier: Apache-2.0
// Programmable-polynomial CRC engine: nibble-wise, reflected, table driven.
//
//   per byte:  crc ^= byte;  crc = (crc>>4) ^ T[crc & 15];  (twice)
//
// The 16x32 table is loaded by software, so ANY reflected polynomial works
// (CRC-32 for 10BASE-T, CRC-16 for USB, CRC-8 ...).  16 entries (512 flops)
// instead of a 256-entry byte table (8192 flops) keeps it inside the standard
// cell flow with no SRAM macro; a byte-wise table in the IHP SRAM macros is a
// possible later optimisation (see docs/skill.md 5.6).
//
//   0xD0  CRC value (read/write; write = load seed)
//   0xD1  DATA      (write a byte: crc updates, busy for 2 cycles)
//   0xD2  STATUS    (bit0 = busy)
//   0x100-0x10F  TABLE entries
`default_nettype none

module crc_lut (  // module
    input  wire        clk,  // clock
    input  wire        rst_n,  // reset
    input  wire        we,  // write
    input  wire [11:0] addr,  // address
    input  wire [31:0] wdata,  // data
    output reg  [31:0] rdata  // readback
);
  reg [31:0] crc;  // value
  reg [31:0] tbl [0:15];  // table
  reg        busy;  // busy

  wire w_val  = we & (addr == 12'h0D0);  // seed
  wire w_data = we & (addr == 12'h0D1);  // byte
  wire w_tbl  = we & (addr[11:4] == 8'h10);  // table

  wire [31:0] x0 = crc ^ {24'd0, wdata[7:0]};  // mix
  wire [31:0] c1 = {4'd0, x0[31:4]} ^ tbl[x0[3:0]];  // step
  wire [31:0] c2 = {4'd0, crc[31:4]} ^ tbl[crc[3:0]];  // step

  always @(posedge clk) begin  // sequential
    if (w_tbl) tbl[addr[3:0]] <= wdata;
  end

  always @(posedge clk) begin  // sequential
    if (!rst_n) begin  // reset
      crc <= 32'd0; busy <= 1'b0;  // value
    end else begin
      if (w_val && !busy) crc <= wdata;
      if (w_data && !busy) begin
        crc  <= c1;  // value
        busy <= 1'b1;  // busy
      end else if (busy) begin
        crc  <= c2;  // value
        busy <= 1'b0;  // busy
      end
    end
  end

  always @* begin  // combinational
    case (addr)  // select
      12'h0D0: rdata = crc;
      12'h0D2: rdata = {31'd0, busy};
      default: rdata = 32'd0;  // fallback
    endcase
  end
endmodule
`default_nettype wire
