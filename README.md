# Protocol Emulator ASIC

A reprogrammable protocol emulator for the Jane Street / Tiny Tapeout
(IHP sg13g2, 8x4 tiles) competition. Instead of one fixed block per protocol
the chip has **three horizontal-microcode lanes**: each lane executes a
16-step table in which every bit drives one control signal (pin levels and
enables, shift, sample, hold/loop counters, branch). Changing the table changes
the protocol. UART, SPI (modes 0-3) and I2C (stretching, NACK, arbitration,
repeated START) run through it, as do SPI slave, JTAG, SWD, CAN (with
arbitration), 1-Wire, PS/2, USB low-speed TX, 10BASE-T TX and a NoC-link handshake -
three of them at once if needed. See `docs/protocol_coverage.md` for exactly what is
verified and what is not (I2C target, USB/Ethernet RX are not implemented).

* `src/lane.v` - the lane engine, `src/project.v` - top (host interface, 14-pad
  programmable crossbar, 3 lanes, programmable-polynomial CRC, SERV host),
  `src/host_if.v`, `src/crc_lut.v`, `src/serv_host.v` + `src/serv_*.v` (SERV, ISC
  licence) + `src/serv_rom.v` (generated from `fw/gen.c`)
* `fw/gen.c` - the on-chip protocol generator that runs on SERV: write a short
  descriptor to the mailbox, SERV builds the lane's step table
* `tools/uasm.py` - assembler/disassembler, `tools/programs.py` - example
  programs (UART, SPI, I2C, USB-LS, 10BASE-T, PS/2, NoC link)
* `tools/lane_model.py` - golden model used as the cocotb oracle
* `docs/lane_spec.md` - exact semantics and register map
* `docs/verification.md` - verification approach and results
* `docs/skill.md` - research log, rejected alternatives, competitor analysis
* `docs/approach.md` - short plain-language summary

```bash
python3 -m venv .venv && .venv/bin/pip install -r test/requirements.txt
scripts/run_all_tests.sh        # lane-vs-model random, protocol tests, TT test entry, mutation testing
```

Design rule: the hardware provides GENERIC primitives (microcode lanes, a general CRC engine, programmable
edge detectors, a programmable clock-recovering symbol decoder, a timer-capture step); a protocol is only a
configuration plus a program, never a hardware mode. See `docs/holdout.md`.

Architecture: 3 four-pin lanes + 1 wide lane (8 pins, 32 steps, multi-pin shift, START/STOP events) + hardware
line receiver (USB-LS / 10BASE-T clock recovery) + CRC unit + SERV generator. Wide-lane protocols: SPI dual/quad,
I2S, I2C target (`docs/lanex_spec.md`, `docs/linerx.md`).

Status: RTL, SERV on-chip generator, assembler, programs and verification
complete in simulation (26,271 cells, ~50% of the 8x4 area before P&R).
Not yet done: place-and-route / timing closure and gate-level simulation
(Tiny Tapeout CI), receive-side clock recovery for USB/Ethernet.
