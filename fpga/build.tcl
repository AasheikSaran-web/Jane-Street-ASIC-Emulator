# vivado -mode batch -source fpga/build.tcl   (run from the repo root; part = Arty A7-35T, change for -100T)
set part xc7a35ticsg324-1L
set src [glob src/*.v]
read_verilog -sv $src
read_verilog -sv {fpga/uart_bridge.v fpga/fpga_core.v fpga/top_arty.v}
read_xdc fpga/arty_a7.xdc
synth_design -top top_arty -part $part
opt_design
place_design
route_design
report_utilization -file fpga/util.rpt
report_timing_summary -file fpga/timing.rpt
write_bitstream -force fpga/protoemu_arty.bit
