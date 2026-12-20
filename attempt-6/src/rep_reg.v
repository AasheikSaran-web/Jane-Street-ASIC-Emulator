// SPDX-License-Identifier: Apache-2.0
// Replica register kept as its own hierarchy so identical copies never merge.
`default_nettype none

(* keep_hierarchy *)
module rep_reg #(
    parameter W = 1,
    parameter [W-1:0] RV = {W{1'b0}}
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         en,
    input  wire [W-1:0] d,
    output reg  [W-1:0] q
);
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) q <= RV;
    else if (en) q <= d;
  end
endmodule
`default_nettype wire
