# Line receiver (`src/linerx.v`) - programmable clock recovery and symbol decode

Nothing in this block is specific to a protocol. It provides two generic services: **clock recovery** (a phase
counter re-synchronised on every input edge, so a sender whose clock differs is tracked across a whole frame) and
**symbol decoding** driven by a small configuration. Bits are assembled LSB first into a byte FIFO.

| Parameter | Options |
|---|---|
| CODE | 0 level (bit = pin A at the sample point), 1 transition (bit = symbol unchanged), 2 two-phase (interval = two halves, bit = low then high) |
| INVERT | flips every decoded bit |
| TWO_PIN | symbol = {A,B}, else symbol = {A} |
| START | frame begins when the symbol *becomes* `startsym` (the previous symbol was different) |
| END | 0 none (host stops it), 1 symbol == `endsym` at a sample point, 2 two-phase coding violation |
| PERIOD | clocks per symbol interval (per half-interval for two-phase) |
| PADSEL | any two of the 14 pads |

Status: active, end flag, FIFO flags/count (8 deep), overrun, and an exact data-bit counter; a partial last byte is
right-aligned. Registers at 0x300 (see the header comment in the RTL).

A protocol is a *setting*, not a mode. Examples already exercised: a two-pin transition code with an end symbol and a
40-clock interval (low-speed USB), a one-pin two-phase code ending on a coding violation with a 3-clock half-interval
(10BASE-T), and codings used by neither: inverted two-phase, NRZI with the opposite transition sense, plain NRZ, and a
two-pin code in which only pin B ever changes - all recovered with a sender clock off by +-3%
(`test/sys/test_linerx.py`). Measured tolerance of the clock recovery: beyond +-6% for a 40-clock interval.
