# Our approach — Protocol Emulator ASIC

Short, plain-language summary of what we are building and why. The full
research, rejected alternatives and numbers live in `docs/skill.md`.

## The problem (Jane Street competition)

Build an open-source chip, fabricated on IHP 130nm CMOS5L via Tiny Tapeout,
that can speak protocols (UART, SPI, I2C required; low-speed USB and 10 Mbit
Ethernet as stretch) **without hard-wiring each one**. It must be
reprogrammable after fabrication.

- Budget: 8x4 tiles (about 32K cells), 24 digital pins, clock up to 60 MHz.
- About four designs will be taped out. Flexibility is the main criterion;
  fewer protocols with a strong architecture and verification can win.
- Required deliverables: public repo (RTL, tests, passing GDS/precheck),
  architecture and instruction-set docs, an assembler with example programs,
  and a verification write-up.

## Our architecture

1. **Host: SERV**, a tiny bit-serial RISC-V CPU. It loads programs and runs
   firmware. It never bit-bangs pins itself.
2. **Two lanes** (more if area allows). Each lane is a **horizontal-microcode
   engine**: 16 steps of 29 bits, where every bit directly drives one control
   signal (pin level, pin direction, shift, sample, hold counter, loop
   counter, branch). There are no opcodes, so changing the table changes the
   protocol. Lanes run independently, so two protocols can run at once.
3. **SRAM lookup-table block.** An IHP SRAM macro used as a LUT for
   programmable-polynomial CRC and line-decode tables (Manchester, NRZI,
   bit-stuffing). True compute-in-memory is not possible on hardened macros;
   LUT-style memory compute is.
4. **Pins:** `ui_in` and `uo_out` are byte buses, two `uio` pins handshake,
   the remaining `uio` pins go to the lanes.

## What is different about it

- **Not a PIO clone.** Our first lane ISA copied RP2040 PIO vocabulary, so we
  replaced it. Research showed no lane mechanism is novel (patents, a 2011
  paper, a shipping part, and competing entries all cover it), so novelty
  is not claimed there.
- **On-chip generator (stretch).** SERV expands a short descriptor, such as
  `UART, divisor 434, 8N1`, into a lane's microcode table at runtime. The
  other entries found need an outside computer for this.
- **Verification as a feature.** A small Python interpreter runs the same
  microcode table as the RTL, and cocotb compares the two cycle by cycle, so
  any new protocol is tested without new model code. Optional SymbiYosys
  proofs on the engine's counters and branches. Gate-level simulation too.
- **Extra protocol:** a NoC-link valid/ready handshake as a demo, showing the
  lanes handle something unlike the serial buses.

## What we are deliberately not doing

TDC / sub-clock timing, a SUMP logic-analyzer capture unit, bitline
compute-in-memory, out-of-order execution, systolic arrays, a NoC as the
internal bus, and every-lane-a-CPU. Reasons are in `docs/skill.md` §5.5.

## Build order

1. Hand-write the UART 8N1 microcode table to test the field widths.
2. Offline **assembler** (required deliverable) plus the golden Python
   interpreter.
3. Lane engine RTL and cocotb tests; then SPI, I2C, NoC-link tables.
4. SERV integration, bus, pin map; SRAM-LUT block (CRC, line decode).
5. LibreLane run with the SRAM macro, timing closure, gate-level sim.
6. On-chip generator (stretch), USB low-speed, write-up.

## Status (2026-11-13)

Built and verified in simulation (see `docs/verification.md`): 3-lane
microcode engine, programmable crossbar, programmable-polynomial CRC,
assembler, and programs for UART, SPI (4 modes), I2C, USB low-speed TX,
10BASE-T TX, PS/2 and a NoC-link handshake. The host loads the chip through a
hardware nibble interface or by the on-chip generator (SERV firmware that turns
a short descriptor into a lane table; verified word-for-word against the
assembler). **Not yet done:** place-and-route/timing, gate-level simulation. Open housekeeping: GitHub
remote, `author` in `info.yaml`.
