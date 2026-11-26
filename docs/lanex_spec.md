# Wide lane ("lane X") - specification

RTL `src/lanex.v`, executable model `tools/lanex_model.py`, assembler `tools/uasmx.py`,
example programs `tools/programs_x.py`. Same execution model as the 4-pin lane
(`docs/lane_spec.md`: zero-overhead steps, entry actions at step start, exit
actions / branch at step end from registered state) with these additions.

## Why it exists
The 4-pin / 16-step lane cannot hold an I2C target (address compare, ACK, data
loops, START/STOP handling), 16-bit I2S, or SPI dual/quad (one data pin, 1-bit
shifter). Lane X removes those limits.

## Differences from the 4-pin lane
| Feature | 4-pin lane | Lane X |
|---|---|---|
| Pins | 4 | **8** |
| Steps / word | 16 x 32 bit | **32 x 48 bit** (branch address 5 bits) |
| Loop counter | 4 bit | **5 bit** |
| Shifter | 1 bit per step | **1 / 2 / 4 bits per step** on consecutive pins (WIDTH) |
| TX source | FIFO pop | FIFO pop, **CONST register**, or **all-ones** (TXSRC) |
| Event detectors | - | **two programmable edge detectors** (sticky flags): any pin, rising / falling / any edge, optional level qualifier on a second pin (CSR 8, 9) |
| Parity slot, complement pin | yes | no (not needed) |
| Time measurement | no | **free-running 16-bit timer + CAPTURE step flag** (bit 47): latches the timer into CSR 6 and restarts it; CSR 7 reads the live timer (saturates at 0xFFFF) |

## Word (48 bits)
`[7:0]` PIN_OUT, `[15:8]` PIN_OE (OUT=1,OE=0 = KEEP), `[16]` SHIFT, `[17]` DIR (MSB first),
`[18]` SAMPLE, `[19]` HOLD_LOAD, `[20]` ITER_LOAD, `[21]` ITER_DEC, `[26:22]` COND,
`[31:27]` ADDR, `[39:32]` IMM, `[41:40]` TXSRC (0 none, 1 pop, 2 const, 3 ones),
`[42]` RX_PUSH, `[44:43]` WIDTH (0:1, 1:2, 2:4 bits), `[46:45]` EVCLR (b0 detector 0, b1 detector 1), `[47]` CAPTURE.

COND: 0 never, 1 always, 2 iter!=0, 3 iter==0, 4-11 pin n high, 12-19 pin n low,
20 TX FIFO not empty, 21 sample-pin readback != last driven bit, 22 detector-0 flag
(taken -> flag cleared), 23 detector-1 flag (taken -> cleared), 24 "detector 0 not set",
25 "detector 1 not set", 31 HALT.

## Multi-bit shifts
SHIFT with WIDTH w takes w bits from the TX shifter (top bits if MSB first, low bits
otherwise) and drives them on pins `data_base .. data_base+w-1` (bit i of the group
-> pin base+i). SAMPLE with WIDTH w shifts the pins `sample_base ..` into the RX
shifter. Quad SPI = `w4` steps, 2 SCK per byte.

## Registers (block 0x200..0x27F of the chip bus)
+0 CTRL/STATUS (STATUS adds pc[20:16], START flag bit 21, STOP flag bit 22),
+1 TICK_DIV, +2 PINCFG (`[2:0]` data base, `[5:3]` sample base, `[6]` open-drain data),
+3 IDLE (out[7:0], oe[15:8]), +4 FIFO, +5 CONST, +6 captured timer, +7 live timer, +8/+9 detector config
(`[2:0]` pin, `[4:3]` edge 1 rise / 2 fall / 3 any, `[5]` qualify, `[8:6]` qualifier pin, `[9]` qualifier level), +0x20..0x3F table low 32 bits,
+0x40..0x5F table high 16 bits. Pad routing: 0xC5/0xC6 (4 bits per pad: 0 none,
1..8 = lane X pin); a pad may be driven by both a 4-pin lane and lane X (OR).

## Cost
~164,000 um2 synthesized (about 2.5 x a 4-pin lane): chip total 683,042 um2 =
~68% of the 8x4 area before place-and-route. See docs/verification.md for levers.
