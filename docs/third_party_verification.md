# Third-party verification

Every protocol test in `test/sys` was first written against reference models written by the author of the design. That
is weak evidence: a misunderstanding of a spec ends up in both the program and the model. This page lists the
**independent code** (written and maintained by other people) that the chip is now also checked against, what each check
covers, and what is still checked only against our own models.

The checks live in `test/sys/test_tp_*.py` and run in `scripts/run_all_tests.sh`. Install the packages with
`requirements-thirdparty.txt`. None of this code is part of the design; the two small files that are copied into the repo
(`tools/third_party/`) keep their license files and are unmodified.

## What is checked against what

| Protocol | Third-party code | Direction / scope | Test |
|---|---|---|---|
| UART | `cocotbext-uart` UartSource / UartSink (Forencich, MIT) | chip TX to sink and source to chip RX; 8N1, 8N2, 7N1, 5N1 at 125 kbaud | `test_tp_uart` |
| UART with parity | sigrok `uart` decoder | chip TX 8E1, 8O1, 7E2, 8N2, 5O1; parity checked by the decoder | `test_tp_sigrok` |
| SPI | `cocotbext-spi` SpiSlaveLoopback and SpiMaster (Chang, MIT) | chip master modes 0-3 at two speeds (MOSI and MISO); chip slave modes 0-3 | `test_tp_spi` |
| I2C | `cocotbext-i2c` I2cMemory and I2cMaster (Forencich, MIT); sigrok `i2c` | chip master: page write, pointer set, repeated-START read. Chip target: write and read roles at 100 and 400 kHz. Sigrok decodes the master transaction | `test_tp_i2c`, `test_tp_sigrok` |
| JTAG | `cocotbext-jtag` JTAGMonitor (Daxzio, MIT) | independent TAP state machine decodes the chip master's IDCODE scan, IR scan, 16-bit DR write and readback | `test_tp_jtag` |
| SWD | sigrok `swd` decoder | line reset, IDCODE read, CTRL/STAT write and read, WAIT and FAULT acknowledgements | `test_tp_sigrok` |
| CAN | Tindell `canframe.py` (MIT); sigrok `can` decoder | chip TX: ID (std and 29-bit), DLC, data, CRC-15 sequence equal to the reference, ACK slot, EOF, no warnings. Chip RX/ACK/error frames: Tindell frame bits (earlier work) | `test_tp_sigrok`, `test_can_ref`, `test_can_rx` |
| USB low-speed | valentyusb packet encoder (Valenty, BSD-3); sigrok `usb_signalling` + `usb_packet` | RX of 11 valentyusb-encoded packets (tokens, handshakes, data; CRC5, CRC16, NRZI, stuffing, EOP) at 0 and +-2 % sender error, bit-identical; TX levels equal valentyusb's; sigrok decodes SETUP/IN/OUT, ACK, DATA0 with CRC ok | `test_tp_usb`, `test_tp_sigrok` |
| 10BASE-T | `scapy` (Ether/IP/UDP builder and dissector), `crccheck` CRC-32 | TX: scapy dissects the frames the chip sent, FCS equals crccheck. RX: scapy-built frames at 0 and +-2 % error arrive byte-identical. **Manchester polarity has no third-party reference** | `test_tp_eth` |
| 1-Wire | sigrok `onewire_link` + `onewire_network`; crccheck CRC-8/MAXIM | reset and presence, Read ROM 0x33, 64-bit ROM with the CRC byte equal to crccheck's; every slot at least 60 us | `test_tp_sigrok` |
| PS/2 | sigrok `ps2` decoder | device TX, 4 bytes, odd parity and stop bit checked by the decoder | `test_tp_sigrok` |
| I2S | sigrok `i2s` decoder | master TX, 10 stereo 16-bit words, L/R alternate | `test_tp_sigrok` |
| WS2812 | sigrok `rgb_led_ws281x` | 5 LEDs, colours equal | `test_tp_sigrok` |
| DMX512 | sigrok `uart` + `dmx512` | BREAK 100 us, MAB 11.5 us, start code, 4 slots | `test_tp_sigrok` |
| CRC engine | `crccheck` (104 distinct algorithms, width 1-32), `crcmod`, `zlib` | check string and random data per algorithm, every reflect/init/xor variant | `test_tp_crc` |

## What the third-party code found

1. **1-Wire slots had no timing margin.** The sigrok `onewire_link` decoder rejected the chip's write and read slots as
   "slot too short": they were exactly 60.0 us at 60 MHz, the minimum the Maxim timing allows. The programs now use 62 us
   slots (`tools/programs.py`, `onewire_write` and `onewire_read`).
2. **Unknown decoder options are silent.** Misspelled sigrok options (for example `num_stop_bits`, `bitrate`) are accepted
   and ignored, which made two early checks run with default settings. `tools/sigrok_run.py` now rejects unknown options.
3. The USB bus idles at SE1 in the testbench because the pad model can only pull low; the sigrok USB test models the
   host's D+ pull-down so that idle reads as J. This is a testbench property, not a chip finding.

## Still checked only against our own models

* **HD44780 (4-bit), PDM microphone, NoC valid/ready link, autobaud, pulse-width measurement.** No third-party decoder or
  model exists for these (sigrok has no decoder for HD44780 or PDM; NoC valid/ready is project-specific).
* **UART receive with parity and 9-bit frames**, **SPI dual/quad**, **I2C target arbitration and clock stretching**,
  **SWD parity rejection**, **CAN error and overload frames** (the sigrok `can` decoder accepts well-formed frames only).
* **10BASE-T Manchester polarity.**
* **USB RX at 1.5 Mb/s with the real packet timing and bus turnaround** (valentyusb is an encoder only).

## Licenses

GPL packages (scapy, GPL-2; pysigrok and its sigrok decoders, GPL-3+) are used only at test time and installed from PyPI; they
are not copied into this repository. MIT and BSD code is either installed from PyPI or kept under `tools/third_party/` with its
license file.
