// SPDX-License-Identifier: Apache-2.0
// General CRC engine (Rocksoft model): any width 1..32, any polynomial, optional input
// bit-reflection (refin), optional output reflection (refout), 1..8 bits per write.
// Bit-serial LFSR, MSB-first register:  fb = crc[w-1] ^ bit;  crc = (crc << 1) ^ (fb ? poly : 0)
// Initial value and final XOR are applied by software (write / read the value register).
//
//   0xD0 VALUE  (r/w; read applies refout)    0xD3 POLY (normal form, as in catalogues)
//   0xD1 DATA   (w: process the low `nbits` bits)
//   0xD4 CFG    [4:0] width-1  [5] refin  [6] refout  [9:7] nbits-1
//   0xD2 STATUS [0] busy [1] register is zero.  A block may also push single bits (fv/fbit).
`default_nettype none

module crc_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        we,
    input  wire [11:0] addr,
    input  wire [31:0] wdata,
    input  wire        fv,  // feed
    input  wire        fbit,  // feed bit
    output wire        zero,  // remainder
    output reg  [31:0] rdata
);
  reg [31:0] crc, poly;  // state
  reg [9:0]  cfg;  // configuration
  reg [7:0]  dreg;  // data
  reg [3:0]  k;  // bit index
  reg        busy;  // busy

  wire [4:0] wm1   = cfg[4:0];
  wire       refin = cfg[5];
  wire       refout = cfg[6];
  wire [2:0] nbm1  = cfg[9:7];
  wire [31:0] mask = (wm1 == 5'd31) ? 32'hFFFFFFFF : ((32'd1 << (wm1 + 5'd1)) - 32'd1);

  wire w_val  = we & (addr == 12'h0D0);
  wire w_data = we & (addr == 12'h0D1);
  wire w_poly = we & (addr == 12'h0D3);
  wire w_cfg  = we & (addr == 12'h0D4);

  wire in_bit = refin ? dreg[k[2:0]] : dreg[{1'b0, nbm1} - k[2:0]];  // next input bit
  wire top    = crc[wm1];  // register msb
  wire use_f  = fv & ~busy;  // external bit
  wire fb     = top ^ (use_f ? fbit : in_bit);  // feedback
  assign zero = (crc == 32'd0);  // remainder
  wire [31:0] nxt = ((crc << 1) & mask) ^ (fb ? (poly & mask) : 32'd0);  // next state

  reg [31:0] rev;  // reflected value
  integer i;
  always @* begin
    for (i = 0; i < 32; i = i + 1) rev[i] = crc[31 - i];
  end
  wire [31:0] rev_w = rev >> (6'd31 - {1'b0, wm1});  // reflect within width

  always @(posedge clk or negedge rst_n) begin  // sequential
    if (!rst_n) begin  // reset
      crc <= 32'd0; poly <= 32'd0; cfg <= 10'h39F; dreg <= 8'd0; k <= 4'd0; busy <= 1'b0;
    end else begin
      if (w_poly) poly <= wdata;  // poly
      if (w_cfg)  cfg  <= wdata[9:0];  // cfg
      if (w_val && !busy) crc <= wdata & mask;  // seed
      if (use_f) crc <= nxt;  // fed bit
      else if (w_data && !busy) begin
        dreg <= wdata[7:0]; k <= 4'd0; busy <= 1'b1;
      end else if (busy) begin
        crc <= nxt;
        if (k[2:0] == nbm1) busy <= 1'b0; else k <= k + 4'd1;
      end
    end
  end

  always @* begin  // combinational
    case (addr)
      12'h0D0: rdata = refout ? rev_w : crc;
      12'h0D2: rdata = {30'd0, zero, busy};
      12'h0D3: rdata = poly;
      12'h0D4: rdata = {22'd0, cfg};
      default: rdata = 32'd0;
    endcase
  end
endmodule
`default_nettype wire
