# FPGA bring-up (Digilent Arty A7, Vivado)

Optional evidence step: the official page says FPGA testing is not required, only suggested before the ASIC flow.

| File | Purpose |
|---|---|
| `uart_bridge.v` | USB-UART (1 Mbaud) to the chip's host nibble port (not part of the ASIC) |
| `fpga_core.v` | Board-independent wrapper: ASIC top + bridge |
| `top_arty.v`, `arty_a7.xdc` | Arty A7 top: 100 -> 60 MHz MMCM, pads on Pmod JA/JB, pull-ups |
| `build.tcl` | `vivado -mode batch -source fpga/build.tcl` (from the repo root; edit the part for the -100T) |
| `board.py`, `selftest.py` | PC driver and hardware self-test (`pip install pyserial`) |
| `tb_fpga.v`, `test_bridge.py`, `Makefile` | Simulation of the whole FPGA path (`make -C fpga`) |

Pads: JA[7:0] = `uio[7:0]`, JB[2:0] = `ui_in[7:5]`, JB[5:3] = `uo_out[7:5]`.
Self-test wiring: one jumper between JA pin 1 (`uio0`) and JA pin 7 (`uio4`). Run
`python fpga/selftest.py /dev/cu.usbserial-XXXX` (the second FT2232 port is the UART).

Protocol: `01 AH AL D3 D2 D1 D0` -> write, reply `AA`; `02 AH AL` -> read, reply 4 bytes.
Limits: a register access takes about 70 us, so 4-deep lane FIFOs cannot be streamed at 1 Mbaud; the self-test
preloads 4 bytes at 1 Mbaud and streams at 60 kbaud.
Not yet done: Vivado has not been run (no Vivado here); Yosys maps the design to 7-series cells (about 5,100 LUTs,
1,880 FFs, 1 MMCM) and the pin names must be checked against your board revision's master XDC.
