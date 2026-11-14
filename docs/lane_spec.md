# Lane specification (cycle-accurate)

Executable reference: `tools/lane_model.py`. RTL: `src/lane.v`. The two are
compared clock-for-clock on random microcode (see `docs/verification.md`).

## 1. What a lane is

A lane is a tiny sequencer that owns 4 pins. It executes a table of up to 16
**steps**. Every bit of a 32-bit step word drives one control signal directly
(horizontal microcode): there is no opcode and no decoder. Changing the table
changes the protocol; nothing else is protocol specific.

State per lane: 16x32 step table, `pc`, hold counters (`tick_cnt` 16 bit,
`hold_cnt` 8 bit), 4-bit loop counter `iter`, 8-bit TX shifter, 8-bit RX
shifter, parity bit, last-driven-data-bit, pin output/enable registers, 4-deep
TX and RX byte FIFOs, 2-flop input synchronisers, a few CSRs.

## 2. Step word

| Bits | Field | Meaning |
|---|---|---|
| 3:0 | PIN_OUT | level per lane pin |
| 7:4 | PIN_OE | 1 = drive, 0 = release (open-drain / Z). **OUT=1, OE=0 = KEEP** the pin's previous level and enable |
| 8 | SHIFT_EN | at step start: shift the TX shifter onto the data pin |
| 9 | SHIFT_DIR | 0 = LSB first, 1 = MSB first (TX and RX) |
| 10 | SAMPLE_EN | at step end: shift the sample pin into the RX shifter |
| 11 | HOLD_LOAD | step lasts `IMM x TICK_DIV` clocks (IMM 0 -> 1); else exactly 1 clock |
| 12 | ITER_LOAD | `iter <= IMM[3:0]`, parity cleared |
| 13 | ITER_DEC | `iter <= iter-1`. **ITER_LOAD+ITER_DEC together = PARITY SLOT** (see 5) |
| 17:14 | COND | branch condition (section 4) |
| 21:18 | ADDR | branch target |
| 29:22 | IMM | hold ticks / loop count (shared: `hold` and `iload` cannot both be used in one step) |
| 30 | TX_POP | at step start: load TX shifter from the TX FIFO (empty -> 0xFF and `tx_underrun`) |
| 31 | RX_PUSH | at step end: push the RX shifter into the RX FIFO (full -> dropped, `rx_overrun`) |

## 3. Timing semantics

* A step lasts exactly **D = HOLD_LOAD ? max(IMM,1) x max(TICK_DIV,1) : 1**
  clocks. There is **zero overhead between steps**: the next step's *entry
  actions* (pin update, shift, pop, counter updates) happen on the same clock
  edge that ends the previous step.
* **Entry actions** (start of a step): TX_POP, then SHIFT, ITER_LOAD/DEC,
  parity, pin registers (so pin changes are visible for the whole step), hold
  counters load.
* **Exit actions** (last clock of a step): SAMPLE, RX_PUSH, then the branch is
  evaluated from **registered** state (so a step's own sample is not visible to
  its own COND; use a following 1-clock step).
* Branch: `pc <= COND ? ADDR : pc+1` (wraps at 16). COND 15 halts: `running`
  clears, `done` sets, pins keep their levels, `pc` stays on the halting step
  (the host reads it as a result code, e.g. NACK vs arbitration lost).
* Inputs go through 2 flops: a sampled value is 2 clocks old.

## 4. Conditions

`0` never (fall through) - `1` always - `2` iter!=0 - `3` iter==0 -
`4..7` pin n high - `8..11` pin n low - `12` TX FIFO not empty -
`13` sample-pin readback != last driven data bit (I2C arbitration; CAN bit error / arbitration, where the sample pin is a separate RX pin) -
`14` parity == 1 - `15` HALT.

Branching on a pin to the same address is the universal **wait**: I2C clock
stretching, NoC `ready`, UART start-bit hunt.

## 5. Pins, data, parity, complement

CSR `PINCFG`: data pin (2 bits), sample pin (2), complement pin (2),
`comp_en`, `par_odd`, `od_data`.

* **Data pin** is driven by SHIFT_EN steps. With `od_data` the shifted bit
  controls the *enable* (bit 0 = pull low, bit 1 = release) and the step's raw
  PIN_OE bit must be 1 (it gates the pull-down).
* **Complement pin** (`comp_en`): driven with `~bit` on SHIFT steps -
  differential signalling (USB D-).
* **Parity slot** (ITER_LOAD+ITER_DEC): drives the data pin with
  `parity ^ par_odd` (TX); with SAMPLE_EN the sample is folded into parity and
  not shifted into RX (RX parity check, then `COND 14`).

## 6. Host interface and register map

Nibble bus: `ui_in[3:0]` data, `ui_in[4]` valid; responses on `uo_out[3:0]`,
`uo_out[4]`. Write = `1,A2,A1,A0,D7..D0`; read = `2,A2,A1,A0` -> 8 nibbles.
12-bit word address, 32-bit data.

| Address | Block |
|---|---|
| 0x000 / 0x040 / 0x080 | lane 0 / 1 / 2 |
| +0 CTRL (w: 1 start, 2 abort, 4 flush FIFOs, 8 clear flags, 16 apply idle pins) / STATUS (r: busy, done, fifo full/empty flags, under/overrun/overflow, tx/rx counts, pc[19:16]) |
| +1 TICK_DIV (16 bit) +2 PINCFG +3 IDLE (out[3:0], oe[7:4]) +4 FIFO (w: push TX, r: pop RX) |
| +0x10..0x1F | step table |
| 0x0C0 / 0x0C1 | pin crossbar (4-bit source per physical pad: lane*4+pin+1) |
| 0x0C2 | ID `0x50454D31` |
| 0x0C4 SERV run, 0x0C8..0x0CF mailbox (descriptor/command for the on-chip generator) |
| 0x0D0 CRC value, 0x0D1 CRC data byte, 0x0D2 CRC busy, 0x100..0x10F CRC nibble table |

Physical pads (14): `uio[7:0]` (bidirectional), `ui_in[7:5]` (input only),
`uo_out[7:5]` (output only; enable ignored).

## 7. Known limits (measured, see verification.md)

* TX FIFO is 4 bytes: sustained throughput is bounded by host byte-push rate
  (one byte per ~15 clocks on the nibble bus).
* Input synchroniser latency (2 clocks) bounds SPI at half-period >= 4 clocks.
* UART RX tolerates about +-2% baud error with mid-bit sampling (6% fails).
* 16 steps per table; the longest program built (PS/2 TX) uses 14.
* Ethernet and USB are **transmit** paths (line coding, CRC, exact bit grid);
  receive-side clock recovery is not implemented.
* 10BASE-T drives a single-ended Manchester level; an external PHY/transformer
  is required (digital emulation only, as scoped in `docs/skill.md`).
