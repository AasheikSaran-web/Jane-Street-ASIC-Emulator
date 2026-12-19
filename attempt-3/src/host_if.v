// SPDX-License-Identifier: Apache-2.0
// Nibble-wide host interface -> 12-bit word-addressed, 32-bit register bus.
//
//   host -> chip : ui_in[3:0] = nibble, ui_in[4] = valid (one nibble per
//                  clock while valid is high; synchronous to clk)
//   chip -> host : uo_out[3:0] = nibble, uo_out[4] = resp_valid
//
//   write: 1, A2 A1 A0, D7 D6 D5 D4 D3 D2 D1 D0      (12 nibbles)
//   read : 2, A2 A1 A0                               -> 8 response nibbles
//          (D7 first) on uo_out with resp_valid high.  Do not start a new
//          command before the response has finished.
`default_nettype none

module host_if (  // module
    input  wire        clk,  // clock
    input  wire        rst_n,  // reset
    input  wire [3:0]  nib_in,  // nibble
    input  wire        valid_in,  // valid
    output reg  [3:0]  nib_out,  // nibble
    output reg         valid_out,  // valid
    output reg         bus_we,  // write
    output reg         bus_re,  // read
    output reg  [11:0] bus_addr,  // address
    output reg  [31:0] bus_wdata,  // data
    input  wire [31:0] bus_rdata  // readback
);
  localparam S_OP = 4'd0, S_A2 = 4'd1, S_A1 = 4'd2, S_A0 = 4'd3,  // constant
             S_D = 4'd4, S_WR = 4'd5, S_RD = 4'd6, S_RESP = 4'd7, S_W = 4'd8, S_W2 = 4'd9;

  reg [3:0]  st;  // state
  reg        op_rd;  // read
  reg [3:0]  cnt;  // count
  reg [31:0] resp;  // response
  reg [3:0]  nib_r;  // nibble
  reg        val_r;  // valid

  always @(posedge clk or negedge rst_n) begin  // sequential
    if (!rst_n) begin  // reset
      st <= S_OP; op_rd <= 0; cnt <= 0; resp <= 0;  // state
      nib_r <= 0; val_r <= 0;  // nibble
      nib_out <= 0; valid_out <= 0;  // nibble
      bus_we <= 0; bus_re <= 0; bus_addr <= 0; bus_wdata <= 0;  // write
    end else begin
      nib_r <= nib_in;  // nibble
      val_r <= valid_in;  // valid
      bus_we <= 1'b0;  // write
      bus_re <= 1'b0;  // read
      valid_out <= 1'b0;  // valid
      case (st)  // select
        S_OP: if (val_r) begin
                if (nib_r == 4'd1)      begin op_rd <= 0; st <= S_A2; end
                else if (nib_r == 4'd2) begin op_rd <= 1; st <= S_A2; end
              end
        S_A2: if (val_r) begin bus_addr[11:8] <= nib_r; st <= S_A1; end
        S_A1: if (val_r) begin bus_addr[7:4]  <= nib_r; st <= S_A0; end
        S_A0: if (val_r) begin
                bus_addr[3:0] <= nib_r;  // address
                cnt <= 0;  // count
                st  <= op_rd ? S_RD : S_D;  // state
              end
        S_D:  if (val_r) begin
                bus_wdata <= {bus_wdata[27:0], nib_r};  // data
                cnt <= cnt + 4'd1;  // count
                if (cnt == 4'd7) st <= S_WR;
              end
        S_WR: begin bus_we <= 1'b1; st <= S_OP; end
        S_RD: begin bus_re <= 1'b1; st <= S_W; cnt <= 0; end
        S_W:  st <= S_W2;  // wait
        S_W2: st <= S_RESP;  // wait
        S_RESP: begin
                // bus_re was asserted last cycle; rdata is valid now only for
                // the first beat, so capture it on entry.
                if (cnt == 4'd0) begin
                  resp      <= {bus_rdata[27:0], 4'b0};  // response
                  nib_out   <= bus_rdata[31:28];  // nibble
                end else begin
                  resp      <= {resp[27:0], 4'b0};  // response
                  nib_out   <= resp[31:28];  // nibble
                end
                valid_out <= 1'b1;  // valid
                cnt <= cnt + 4'd1;  // count
                if (cnt == 4'd7) st <= S_OP;
              end
        default: st <= S_OP;  // fallback
      endcase
    end
  end
endmodule
`default_nettype wire
