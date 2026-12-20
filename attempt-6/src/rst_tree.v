// SPDX-License-Identifier: Apache-2.0
// Reset tree: asynchronous assert, synchronous release, separate leaf flops.
`default_nettype none

module rst_tree #(
    parameter N = 10
) (
    input  wire         clk,
    input  wire         rst_n,
    output wire [N-1:0] leaf
);
  (* keep *) reg s1;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) s1 <= 1'b0;
    else s1 <= 1'b1;
  end
  genvar i;
  generate
    for (i = 0; i < N; i = i + 1) begin : g_leaf
      rep_reg #(.W(1)) u_leaf (.clk(clk), .rst_n(rst_n), .en(1'b1), .d(s1), .q(leaf[i]));
    end
  endgenerate
endmodule
`default_nettype wire
