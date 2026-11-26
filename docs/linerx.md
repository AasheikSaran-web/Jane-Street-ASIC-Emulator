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

## Added generic stages (all off at reset)

Three optional stages sit after the symbol decoder. None is tied to one protocol; a protocol is a register setting.

| Stage | Registers (0x306..0x30A) | What it does |
|---|---|---|
| Sample point | `SPT` | Sample at a programmable number of clocks after an edge instead of mid-interval |
| Stuff filter | `STUFF` | After N equal bits (or N ones only) the next bit is dropped; if it equals them a violation is flagged (and may end the frame). Region ends at bit number `ECRC` |
| CRC feed | `STUFF[5]`, `ECRC` | Kept bits are pushed one by one into the CRC engine; stops after bit `ECRC`. The engine exposes a "remainder is zero" flag |
| Reply sequencer | `REP0`, `REP1`, `PADSEL` | When bit number K has been taken and a condition on the CRC flag holds (or on a violation), drive a level on a pad for M intervals from the next interval boundary |
| Idle-run end | `END` mode 3 | The frame ends after N+1 consecutive end symbols |

`test/sys/test_stuff_generic.py` shows the filter with an HDLC-style stream (drop a 0 after five 1s, NRZ) and a
USB-style stream (six 1s, NRZI) - both unrelated to CAN.

### CAN receive with ACK and error frames (configuration only, no CAN logic)

| Needed behaviour | How it is built |
|---|---|
| Sample at 75 % of the bit | `SPT = 3/4 * period` |
| Destuff SOF..CRC | `STUFF`: N = 5, stop on violation; region ends at `ECRC` |
| CRC-15 check | CRC engine (width 15, poly 0x4599), fed by the receiver; remainder zero = good |
| ACK slot | `REP0`: K = E + 1, condition "remainder zero", level 0, 1 interval |
| CRC error flag | `REP1`: K = E + 3 (after the ACK delimiter), condition "remainder not zero", level 0, 6 intervals |
| Stuff error flag | `REP1` also fires on a violation: 6 dominant intervals from the next bit |
| End of frame | idle-run mode, 7 recessive symbols |

`E` (last CRC bit number = header + 8 * min(DLC,8) + 15) depends on the DLC, so the host or the on-chip CPU writes
`ECRC`, `REP0.K` and `REP1.K` once the header has arrived. This leaves at least 10 bit times at standard length
(a few hundred clocks per bit-time-times-ten, comfortable for the host; slower for the bit-serial on-chip CPU at 1 Mb/s).

Not covered: form errors (a dominant delimiter or EOF bit), the error counters and passive/bus-off states, overload
frames, and receiving while also transmitting.
