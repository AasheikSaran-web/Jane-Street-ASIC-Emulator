# Protocol coverage - what is tested, what is not

"Tested" = run through the real chip (host nibble interface, assembler output)
and checked by an independent model written from the protocol spec, at RTL and
on the synthesized gate-level netlist. See `docs/verification.md`.

## Tested (all pass, RTL and gate level)
| Protocol | Role / scope | Test |
|---|---|---|
| UART | TX and RX; 5-8 bit and **9-bit** (TX pairs, RX two bytes per frame), none/even/odd parity, 1-2 stop; BREAK TX and RX detect; +-2% baud tolerance (6% breaks it) | test_uart, test_more, test_final |
| SPI | **master** modes 0-3, MSB and LSB first, multi-byte, CS held; **slave** modes 0-3 (reliable to SCK half-period >= 8 clocks, degrades below); **dual and quad** master read/write (wide lane) | test_spi, test_more, test_wide |
| I2C | **master** write/read, repeated START, clock stretching, address/data NACK, arbitration loss; ~100 kHz and ~370 kHz timing. **Target** (wide lane): write role and read role, address match, ACK/NACK, repeated START, STOP | test_i2c, test_wide |
| JTAG | master: TAP walk, IDCODE, IR scan, 16-bit DR write+readback, BYPASS | test_more |
| SWD | host: line reset, **JTAG-to-SWD switch sequence (0xE79E)**, DPIDR, CTRL/STAT write+read, SELECT, data-parity rejection, WAIT/FAULT | test_swd, test_final |
| CAN | TX 1 Mb/s, standard **and extended 29-bit** IDs: ACK seen/missing, CRC-15, bit stuffing, arbitration won/lost (incl. std vs ext), bit error detection; **listen-only RX**; **full RX with ACK and error frames** (receiver at 75 % sample point, hardware destuff + CRC-15, ACK slot driven when the CRC is good, CRC-error and stuff-error flags), checked against the third-party `canframe.py` | test_can, test_can_ref, test_can_rx, test_final |
| PS/2 | device->host TX, odd parity | test_extra |
| 1-Wire | master: reset/presence, WRITE 0x33, READ 64-bit ROM, CRC-8 checked by the chip's CRC unit | test_more |
| USB low-speed | **TX** (tokens, handshake, data, CRC5/CRC16, bit stuffing, EOP) and **RX** with **hardware clock recovery** (NRZI decode, EOP, bit count; stuffing removed in software; sender error up to +-6% tolerated) | test_extra, test_linerx |
| 10BASE-T | **TX** (72-byte frame, FCS from the CRC unit) and **RX** with **hardware clock recovery** (Manchester decode, preamble/SFD, FCS valid, +-2% sender error); single-ended, needs an external PHY | test_extra, test_linerx |
| NoC-link | valid/ready 4-phase sender | test_extra |
| I2S | master TX and RX, 16-bit stereo, WS one BCLK ahead of the MSB, constant BCLK (wide lane) | test_wide |
| CRC | CRC-32 / CRC-16-USB / CRC-8-MAXIM from one programmable unit | test_extra |

## NOT implemented / NOT tested (and why)
| Item | Reason |
|---|---|
| I2C target with BOTH roles in one lane | The write-sink program uses 26 of the 32 steps and the read-source program 30; one wide lane runs one role at a time. A second wide lane (~+24% area) would serve both roles |
| SPI 3-wire, I2S 24/32-bit | Not built (16-bit I2S only) |
| Chip area | 68% of 8x4 before place-and-route after adding the wide lane and the line receiver: see docs/verification.md for the levers |
| I2C 10-bit addressing, SMBus | Host-level byte sequences only; not tested |
| SWD AP accesses, multi-drop | Not modelled |
| Timing closure at 60 MHz | Needs place-and-route (Tiny Tapeout CI) |

Measured limits: SPI master half-period >= 4 clocks; SPI slave >= 8 clocks;
sustained UART TX throughput bounded by the host byte-push rate (~15 clocks per
byte) because the TX FIFO is 4 deep.

## Hold-out protocols (never considered during design) - see docs/holdout.md
WS2812, HD44780 (4-bit), PDM microphone, DMX512, UART autobaud, pulse-width measurement: all pass; the autobaud
probe exposed the missing time-measurement primitive, now added generically (`CAPTURE`).

## Generic primitives (protocols are configuration + program, not hardware modes)
* **CRC engine:** any width 1-32, any polynomial, either bit order, reflect options; 15 catalogue algorithms
  (CRC-32, -32C, -16 variants, CRC-15 CAN, CRC-5 USB, CRC-8, -7, -12, -24) match published check values (`test_crc`).
* **Line receiver:** configured by code / polarity / pins / start and end symbol / interval; used for low-speed USB and
  10BASE-T *and* for inverted two-phase, NRZI (opposite sense), plain NRZ and a B-only two-pin code (`test_linerx`).
* **Edge detectors:** two programmable detectors; the I2C target is just one configuration of them.
* **SERV generator (`fw/gen.c`):** a library of *example* programs (Jane Street asks for example programs); it is not
  part of the protocol-agnostic architecture claim.

CAN receive with ACK: not covered are form errors, error counters / passive / bus-off, overload frames, remote frames
and receiving while transmitting.  Verified at RTL and on the synthesized gate-level netlist.
