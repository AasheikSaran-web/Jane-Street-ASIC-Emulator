# Line receiver (`src/linerx.v`) - hardware clock recovery

Jane Street's FAQ: for USB and Ethernet "the more of the protocol work (line coding,
CRC, clock recovery) your chip does itself, the better". This block does the
receive-side clock recovery and line decoding in hardware.

* **Clock recovery:** a phase counter that is **re-synchronised on every line
  edge** (a digital PLL). Between edges it free-runs at the nominal period, so a
  sender with a clock error is tracked across the whole packet and long runs
  without edges (USB: up to 6 equal bits) cause only bounded drift.
* **Mode 1, USB low-speed** (inputs D+ and D-, any two pads): NRZI decode (no
  transition = 1) at 1 bit per `period` clocks (40 at 60 MHz); starts on the first
  J->K transition; EOP (SE0) ends the packet. Bit stuffing is left to software.
* **Mode 2, 10BASE-T Manchester** (one pad): `period` = clocks per half bit (3 at
  10 Mb/s); the counter spans a whole bit cell and snaps to the nearest half-bit
  boundary at each edge; a coding violation (idle) ends the frame.
* Bytes are assembled LSB first into an 8-deep FIFO; BITCOUNT gives the exact number
  of data bits (the last byte is right-aligned if partial). Overrun is flagged.
* Registers at 0x300: CTRL/STATUS, CFG (mode, period), PADSEL, FIFO, BITCOUNT.

Measured (docs/verification.md): USB RX tolerates sender clock error beyond +-6%
(spec +-1.5%); 10BASE-T RX tolerates +-2% (spec +-0.01%).
