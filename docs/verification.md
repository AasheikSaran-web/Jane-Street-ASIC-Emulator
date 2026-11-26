# Verification report

Everything here is reproducible with `scripts/run_all_tests.sh`.

## Strategy (the novel part)

1. **Golden table interpreter.** `tools/lane_model.py` executes *the same
   loaded microcode table* as the RTL, one clock at a time. cocotb drives the
   RTL and the model with identical stimulus and compares every output every
   clock (`test/lane/test_lane_random.py`). Because the model interprets the
   table, **testing a new protocol needs no new reference model** - verification
   scales with reprogrammability instead of with the protocol list.
2. **Randomised microcode.** 120 random programs x 900 clocks (random words,
   config, pin inputs, FIFO traffic, control writes, mid-run table writes):
   ~57k running clocks compared with zero mismatches.
3. **Mutation testing of the testbench itself.** `tools/mutate_lane.py`
   injects 27 plausible RTL bugs (inverted conditions, off-by-one holds,
   swapped shift directions, missing flags, removed synchroniser, ...).
   **27/27 are killed.** One mutant was removed because it is provably
   equivalent (shadowed by the parity-slot encoding).
4. **Independent protocol endpoints.** The chip-level tests check protocol
   behaviour with models written from the protocol specs, *not* from the
   microcode (`tools/protocol_models.py`): UART monitor/sender (exact bit-grid
   timing), SPI slave (4 modes), I2C target (stretching, NACK, read), USB-LS
   decoder (NRZI, de-stuffing, EOP, grid), Manchester decoder, PS/2 host, NoC
   link consumer. A bug cannot hide by being copied into both sides.
5. **End to end through the real host interface.** Every test configures the
   chip with the 12-nibble host protocol and the assembler output.

## Results

| Area | What is proven |
|---|---|
| UART TX | 8 formats (5-8 bits, none/even/odd, 1-2 stop), 521..2 clocks/bit, back-to-back frames, exact grid |
| UART RX | 4 formats at +-2% baud error, parity error and framing error halt codes, 6% error breaks RX (limit characterised) |
| SPI | modes 0-3, half period 50..4 clocks, 1-4 bytes with CS held, exact SCK period; limit probe: 3 clocks fails |
| I2C | write, register read with repeated START, master NACK of last byte, clock stretching (>200 stretched clocks), address NACK, data NACK aborts rest of write, arbitration loss releases both lines; tLOW/tHIGH 5.0/5.05 us @100 kHz and 1.33/1.38 us @~370 kHz |
| USB low-speed TX | SETUP/IN/OUT tokens (CRC5 residue), ACK, DATA packets with stuffing stress; CRC16 from the chip's own CRC engine (residue 0xB001); 40 clocks/bit exact |
| 10BASE-T TX | 72-byte frame, FCS from the CRC engine, Manchester mid-cell transition on every bit, exact half-bit grid at 10 Mb/s |
| CRC engine | one table-driven unit, three polynomials (CRC-32 `0xCBF43926`, CRC-16-USB `0xB4C8`, CRC-8-MAXIM `0xA1` check values) |
| Never-designed-for protocols | PS/2 device TX (odd parity, open-drain, 30-50 us clock), NoC-link 4-phase valid/ready (random consumer latency) - only a new table |
| On-chip generator | SERV (RV32I firmware, 2,360 B) expands a descriptor into a lane table. **19 protocol variants** (UART TX/RX with parity, SPI modes 0-3, I2C start/rep-start/write/read/stop, USB-LS, 10BASE-T, PS/2, NoC) are compared word-for-word with the Python assembler (two independent implementations); the comparison found a real firmware bug (wrong hold in I2C write). SERV-generated UART 8E1 + SPI mode 2 then ran on real pins and passed the independent decoders |
| Concurrency | UART + SPI + I2C simultaneously on 3 lanes, I2C moved to other pads via the crossbar |

## Additional protocols (added later)
SPI slave (4 modes), SPI LSB-first, UART break, JTAG, SWD, CAN (with arbitration) and 1-Wire are covered in
`docs/protocol_coverage.md`. They exposed real program bugs that were fixed (1-Wire write slots had no recovery
time; the CAN mismatch condition needed to compare the separate RX pin, which led to a one-line RTL change that
was re-verified with 1,000+ random programs, 27/27 mutants and the gate-level run).

## Architecture extension (wide lane + line receiver)
* **Wide lane** (`lanex.v`, `docs/lanex_spec.md`): 8 pins, 32 x 48-bit steps, multi-pin shifter, CONST/START-STOP
  event hardware. Same method as the 4-pin lane: golden model `tools/lanex_model.py`, random comparison
  (120 default seeds, 600 fresh seeds x 1,500 clocks), and **26/26 mutants killed** (`tools/mutate_lanex.py`).
* **Line receiver** (`linerx.v`, `docs/linerx.md`): end-to-end USB-LS and 10BASE-T receive tests against independent
  senders with +-1.5/3/6% (USB) and +-2% (Ethernet) clock error; **11/11 mutants killed** (`tools/mutate_linerx.py`).
  Testing found a real RTL bug (a late mid-bit edge decided a Manchester bit twice) which is fixed; the mutation
  run exposed two test gaps (FIFO overrun, stale K line) which are now covered.
* Programs on the wide lane: SPI dual/quad, I2S TX/RX, I2C target (write role, read role), all verified against
  independent models (`test_wide`).

## Generalisation pass
CRC engine: 15 catalogue algorithms + 150 random configurations vs a bit-serial reference. Event detectors and the
line receiver are configured only through generic parameters; wide lane 32/32 and line receiver 15/15 mutants killed.

## Hold-out validation (protocol-agnostic check)
Six protocols not considered during design (docs/holdout.md) pass with independent device-limit models; the one that
failed (autobaud) led to a generic timer-capture step in the wide lane (29/29 mutants killed, directed test for timer
saturation and capture).

## Area (generic Yosys + IHP sg13g2 mapping, no P&R)

Without SERV: 13,729 cells / 0.264 mm2. (Later: after the wide lane and line receiver the total is 37,669 cells / 0.683 mm2 =
~68% of 8x4 - see the end of this section.) **With SERV + 128 B RAM + ROM + mailbox:
26,271 cells / 0.497 mm2 = ~50% of the 8x4 tile area** (~82% of the 32K-cell
rule of thumb). No SRAM macro is used. This is tighter than comfortable for
place-and-route; if routing/timing fails, first levers are: 2 lanes instead
of 3 (-~1.2K flops), RAM 128 B -> 64 B, mailbox 8 -> 6 words.
**Not verified yet:** place-and-route, timing closure, gate-level simulation
(the Tiny Tapeout CI flow runs them).

## CAN receive (ACK + error frames) and the generic stages
- `test_can_rx`: 4 tests - 25+ third-party reference frames at 1 Mb/s and 500 kb/s (std + ext, worst-case stuffing),
  ACK slot position/length checked to 0-5 clocks, exact bit count, TXD idle drive, CRC-error flag, stuff-error flag
  (header and in-frame), sample-point register. `test_can_ref`: transmit waveform equals `canframe.py` bit for bit.
- `test_stuff_generic`: the same stuff filter used HDLC-style and USB-style.
- Mutation testing of `linerx.v`: 33/33 killed (18 new mutants for the stuff filter, CRC feed, reply sequencer, sample
  point, idle-run end). Lane 27/27, wide lane 32/32.
- Gate-level simulation of the synthesized netlist passes test_smoke, test_can_rx, test_stuff_generic, test_linerx, test_crc.
- Area after the change: 669,270 um2 (was 657,896).
