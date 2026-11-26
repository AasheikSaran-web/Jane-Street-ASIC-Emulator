# Hold-out validation: is the hardware protocol-agnostic?

Design rule: the hardware must not be shaped around the protocols it was tested with. To test that,
protocols that were **never considered during design** are implemented with the existing blocks and
checked by independent models that enforce each device's real timing limits. A protocol that does not fit is
treated as a hardware gap and fixed with a *generic* primitive, not a protocol-specific block.

| Hold-out protocol | Result | Hardware change needed |
|---|---|---|
| WS2812 LED chain (data-dependent pulse WIDTH, 800 kHz, 50 us reset) | pass, all pulses within +-150 ns | none |
| HD44780 LCD, 4-bit parallel bus + strobe (init, two lines of text) | pass, E width/cycle + data setup meet the datasheet | none (found and fixed a real E-cycle timing bug in my first program) |
| PDM microphone (clock out, 1-bit stream in, 2.5 MHz) | pass, bit-exact, tone correlation 0.999 | none |
| DMX512 (100 us BREAK, MAB, start code + slots, 250 kbaud 8N2) | pass | none (composed from UART programs) |
| UART at an UNKNOWN baud rate (autobaud) | **failed at first**: a lane could not measure time | **added a generic timer-capture step** (`CAPTURE`, CSR 6/7); now passes at 26/77/521/1250 clocks per bit |
| Pulse-width measurement (servo / ultrasonic echo / IR / DShot style) | pass, 50 ns to 800 us within +-2 clocks | same generic capture |

What this does and does not show: these six pass without protocol-specific hardware, and the one failure led to a
general primitive. It does **not** prove all protocols work. Known structural limits remain (docs/protocol_coverage.md):
16/32-step tables, no arithmetic in a lane, <= 8 pins / <= 4-bit parallel shifts, 60 MHz clock, 16-bit timer
(saturates at 1.09 ms), and `linerx` supports only NRZI and Manchester line codes (see "protocol-shaped blocks").

## Generalisation pass (primitives, not protocol modes)
Jane Street asks that the chip support protocols it was not designed for, and also that it does line coding, CRC and
clock recovery itself. Both are met by making those functions *programmable*, never named after a protocol:
* CRC: a general engine (width 1-32, any polynomial, bit order, reflect options; checked against 15 published catalogue
  algorithms incl. 15-bit and 5-bit CRCs) replaced the fixed reflected table.
* Event flags: two programmable edge detectors replaced the fixed START/STOP pair.
* Line receiver: orthogonal parameters (code, polarity, pins, start/end symbol, interval) replaced two named modes.

## Protocol-shaped blocks (before the generalisation pass)
* `linerx.v` knows two line codes (USB-style NRZI+SE0 and Manchester). A new line code needs a new mode.
* The wide lane's START/STOP event flags are I2C-shaped (SDA/SCL edge pair on pins 0/1).
* The 4-pin lane's parity slot is UART-shaped.
* The SERV firmware generator only knows the original 11 programs by name.
These work, but they are the places a new protocol could expose a limit.
