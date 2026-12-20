// SPDX-License-Identifier: Apache-2.0
// Reset tree: asynchronous assert, synchronous release, registered leaf copies.
`default_nettype none

module rst_tree #(
    parameter N = 10
) (
    input  wire         clk,
    input  wire         rst_n,
    output wire [N-1:0] leaf
);
  (* keep *) reg s1;
  (* keep *) reg [N-1:0] q;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) s1 <= 1'b0;
    else s1 <= 1'b1;
  end
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) q <= {N{1'b0}};
    else q <= {N{s1}};
  end
  assign leaf = q;
endmodule
`default_nettype wire
