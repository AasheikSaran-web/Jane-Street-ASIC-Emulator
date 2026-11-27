// SPDX-License-Identifier: Apache-2.0
// UART -> host-nibble bridge (FPGA bring-up only, not part of the ASIC).
// PC frame:  0x01 AH AL D3 D2 D1 D0  -> chip write, replies 0xAA
//            0x02 AH AL              -> chip read,  replies D3 D2 D1 D0
// (AH = address[11:8], AL = address[7:0]); 8N1, CPB clocks per bit.
`default_nettype none

module uart_bridge #(parameter CPB = 60, parameter GAP = 60000) (
    input  wire       clk,  // clock
    input  wire       rst_n,  // reset
    input  wire       rxd,  // serial in
    output reg        txd,  // serial out
    output reg  [3:0] nib,  // to chip
    output reg        nval,  // to chip
    input  wire [3:0] rnib,  // from chip
    input  wire       rval  // from chip
);
  // ---- receiver
  reg [1:0]  rs;  // sync
  reg [15:0] rc;  // counter
  reg [3:0]  rb;  // bit
  reg        rbusy, rv;  // state
  reg [7:0]  rsh, rd;  // data
  always @(posedge clk) begin  // sequential
    rv <= 1'b0;
    rs <= {rs[0], rxd};
    if (!rst_n) begin rbusy <= 0; rc <= 0; rb <= 0; rs <= 2'b11; end
    else if (!rbusy) begin
      if (!rs[1]) begin rbusy <= 1; rc <= CPB / 2; rb <= 0; end
    end else if (rc == 0) begin
      rc <= CPB - 1;
      rb <= rb + 4'd1;
      if (rb == 0) begin if (rs[1]) rbusy <= 0; end
      else if (rb <= 8) rsh <= {rs[1], rsh[7:1]};
      else begin rbusy <= 0; if (rs[1]) begin rd <= rsh; rv <= 1; end end
    end else rc <= rc - 16'd1;
  end

  // ---- transmitter
  reg        tstart;  // request
  reg [7:0]  td;  // data
  reg        tbusy;  // busy
  reg [9:0]  tsh;  // shifter
  reg [15:0] tc;  // counter
  reg [3:0]  tb;  // bit
  always @(posedge clk) begin  // sequential
    if (!rst_n) begin txd <= 1; tbusy <= 0; tc <= 0; tb <= 0; end
    else if (!tbusy) begin
      if (tstart) begin tsh <= {1'b1, td, 1'b0}; tbusy <= 1; tc <= CPB - 1; tb <= 0; end
    end else begin
      txd <= tsh[0];
      if (tc == 0) begin
        tc <= CPB - 1; tsh <= {1'b1, tsh[9:1]}; tb <= tb + 4'd1;
        if (tb == 9) begin tbusy <= 0; txd <= 1; end
      end else tc <= tc - 16'd1;
    end
  end

  // ---- command engine
  localparam S_RX = 0, S_SEND = 1, S_WAIT = 2, S_ACK = 3, S_RESP = 4, S_TX = 5, S_TXW = 6;
  reg [2:0]  st;  // state
  reg [3:0]  nb;  // bytes
  reg [7:0]  cmd, ah, al;  // frame
  reg [31:0] dat;  // data
  reg [47:0] sh;  // nibbles
  reg [3:0]  k;  // count
  reg [31:0] rr;  // response
  reg [3:0]  rn;  // nibbles
  reg [15:0] gap;  // watchdog
  reg [2:0]  tn;  // reply bytes
  reg [31:0] tq;  // reply data
  reg [7:0]  ackb;  // reply
  always @(posedge clk) begin  // sequential
    tstart <= 1'b0;
    nval <= 1'b0;
    if (!rst_n) begin st <= S_RX; nb <= 0; gap <= 0; nib <= 0; end
    else case (st)
      S_RX: begin
        if (rv) begin
          gap <= 0;
          nb <= nb + 4'd1;
          case (nb)
            0: begin cmd <= rd; if (rd != 8'd1 && rd != 8'd2) nb <= 4'd0; end
            1: ah <= rd;
            2: begin al <= rd; end
            3: dat[31:24] <= rd;
            4: dat[23:16] <= rd;
            5: dat[15:8]  <= rd;
            6: dat[7:0]   <= rd;
            default: ;
          endcase
          if (nb == 2 && cmd == 8'd2) begin
            sh <= {4'h2, ah[3:0], rd, 32'd0}; k <= 0; st <= S_SEND; nb <= 0;
          end
          if (nb == 6 && cmd == 8'd1) begin
            sh <= {4'h1, ah[3:0], al, dat[31:8], rd}; k <= 0; st <= S_SEND; nb <= 0;
          end
        end else if (nb != 0) begin
          gap <= gap + 16'd1;
          if (gap == GAP) begin nb <= 0; gap <= 0; end
        end
      end
      S_SEND: begin
        nib <= sh[47:44]; nval <= 1'b1; sh <= {sh[43:0], 4'd0}; k <= k + 4'd1;
        if (k == ((cmd == 8'd1) ? 4'd11 : 4'd3)) begin
          k <= 0;
          st <= (cmd == 8'd1) ? S_ACK : S_RESP;
        end
      end
      S_ACK: begin
        k <= k + 4'd1;                                  // let the write land (host_if + bus)
        if (k == 4'd5) begin td <= 8'hAA; tn <= 3'd0; tstart <= 1'b1; st <= S_TXW; end
      end
      S_RESP: begin
        if (k == 0) begin rn <= 0; gap <= 0; k <= 4'd1; end
        else begin
          gap <= gap + 16'd1;
          if (rval) begin
            rr <= {rr[27:0], rnib}; rn <= rn + 4'd1;
            if (rn == 4'd7) begin tq <= {rr[27:0], rnib}; tn <= 3'd4; st <= S_TX; end
          end else if (gap == 16'd300) begin tq <= 32'hEEEEEEEE; tn <= 3'd4; st <= S_TX; end
        end
      end
      S_TX: begin
        if (!tbusy && !tstart) begin
          td <= tq[31:24]; tq <= {tq[23:0], 8'd0}; tstart <= 1'b1; tn <= tn - 3'd1;
          st <= S_TXW;
        end
      end
      S_TXW: begin
        if (!tstart && tbusy == 1'b0 && !tstart) st <= (tn == 0) ? S_RX : S_TX;
        if (tstart) st <= S_TXW;
      end
      default: st <= S_RX;
    endcase
  end
endmodule
`default_nettype wire
