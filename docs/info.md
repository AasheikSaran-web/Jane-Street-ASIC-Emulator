<!---
This file is used to generate the project datasheet.
-->

## How it works

This chip is a reprogrammable protocol emulator. It contains no fixed UART, SPI or I2C block:
the hardware provides generic primitives, and a protocol is a configuration plus a small program.
Changing the program changes the protocol after fabrication.

Main blocks:

- **Microcode lanes (3 x 4-pin lanes + 1 wide 8-pin lane).** Each lane runs a table of steps
  (16 steps for a 4-pin lane, 32 for the wide lane). Every bit of a step word directly drives one
  control signal: pin levels and output enables, shift out, sample in, hold time, loop counter and
  branch condition. There is no opcode decoder, so steps follow each other with zero overhead and
  cycle-exact timing. Branch conditions include pin high/low (used for waits such as I2C clock
  stretching), loop counters, TX FIFO not empty, parity, and bus-contention detection (I2C/CAN
  arbitration). Each lane has 4-byte TX and RX FIFOs. Lanes run independently, so several
  protocols can run at the same time.
- **Programmable pin crossbar.** Maps any lane pin to the physical pads (uio[7:0], ui_in[7:5],
  uo_out[7:5]).
- **Programmable CRC engine.** Any width up to 32 bits and any polynomial (CRC-32, CRC-16-USB,
  CRC-15-CAN, CRC-8, ...).
- **Line receiver.** Clock recovery for low-speed USB (NRZI) and 10BASE-T (Manchester) receive.
- **SERV RISC-V core.** An on-chip generator: the host writes a short descriptor (for example
  "UART, divisor 434, 8N1") to a mailbox and SERV writes the matching lane program.
- **Host interface.** A 4-bit nibble bus on ui_in / uo_out gives access to a 12-bit word-addressed,
  32-bit register map (lane registers, step tables, crossbar, CRC, SERV mailbox).

Protocols verified in simulation include UART (TX/RX, 5-9 bits, parity), SPI modes 0-3
(master and slave, dual/quad), I2C (master, and target on the wide lane), JTAG, SWD, CAN (TX and RX
with ACK), 1-Wire, PS/2, I2S, low-speed USB and 10BASE-T (TX, and RX with clock recovery), plus
several protocols that were not considered during design (WS2812, DMX512, HD44780).
See docs/protocol_coverage.md for details.

The design is signed off at 50 MHz in all process corners.

## How to test

**Host interface** (synchronous to clk): put a nibble on ui_in[3:0] with ui_in[4] (valid) high;
one nibble is taken per clock while valid is high. Responses come back on uo_out[3:0] with
uo_out[4] (response valid) high.

- Write: nibbles `1, A2, A1, A0, D7 ... D0` (12-bit address, 32-bit data, most significant first)
- Read: nibbles `2, A2, A1, A0`, then 8 response nibbles (D7 first) appear on uo_out.
  Wait for the response before starting a new command.

**Quick check:** after reset, read address `0x0C2`. It returns the ID `0x50454D31` ("PEM1").

**Running a protocol (example: UART transmit on lane 0):**

1. Assemble a lane program with the assembler (`tools/uasm.py`); example programs for UART, SPI,
   I2C and others are in `tools/programs.py`.
2. Write the lane settings (clock divider at `0x001`, pin configuration at `0x002`, idle pin
   levels at `0x003`) and the step table at `0x010`-`0x01F`.
3. Map the lane's pin to a pad with the crossbar registers (`0x0C0`/`0x0C1`).
4. Push data bytes into the TX FIFO (`0x004`) and write 1 to the control register (`0x000`) to start.
5. Watch the waveform on the selected pad with a logic analyzer; read status from `0x000`.

Lanes 1 and 2 are at `0x040` and `0x080`. The full register map is in docs/lane_spec.md, and
`fpga/board.py` is a reference host driver.

## External hardware

None is needed for basic tests: a logic analyzer on the output pads is enough to see the protocol
waveforms. To talk to real devices, connect them through a PMOD: a USB-UART adapter, SPI flash or
sensors, or I2C devices (I2C needs pull-up resistors on SDA/SCL). 10BASE-T needs an external
PHY/transformer, and low-speed USB needs the usual USB pull-up/series resistors.
