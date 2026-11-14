"""Protocol programs for the lane, as parameterised assembler source.

These are the Python reference of what the on-chip generator (SERV firmware)
will emit from a compact protocol descriptor: e.g. uart_tx(div=521, ...) is
the table for the descriptor {UART, divisor 521, 8N1}.

Lane pin conventions (lane-local pins 0..3):
  UART  : p0 = TX / RX
  SPI   : p0 = SCK, p1 = MOSI, p2 = MISO, p3 = CS (active low)
  I2C   : p0 = SDA (open drain), p1 = SCL (open drain)
  USB-LS: p0 = D+, p1 = D- (comp pin)
  10BASE-T: p0 = TX (Manchester line level)
"""


def uart_tx(div, nbits=8, parity=None, stop=1):
    """Streams bytes from the TX FIFO while it is non-empty. div = clocks/bit."""
    assert 5 <= nbits <= 8 and parity in (None, "even", "odd") and 1 <= stop <= 15
    odd = 1 if parity == "odd" else 0
    s = [f".cfg tick_div={div} data_pin=0 par_odd={odd} idle=0x11",
         "pre:   p0=H pop iload=%d" % nbits,
         "start: p0=L hold=1",
         "bits:  p0=L shift hold=1 idec cond=iter_nz goto=bits"]
    if parity:
        s.append("par:   p0=L ps hold=1")
    s += [f"stop:  p0=H hold={stop} cond=txf_ne goto=pre",
          "end:   p0=H cond=halt"]
    return "\n".join(s) + "\n"


def uart_rx(half_div, nbits=8, parity=None, continuous=True):
    """half_div = clocks per HALF bit.  Received byte is in the RX FIFO
    (LSB-first shift: for nbits<8 the data sits in the top nbits bits).
    Halts at 'ferr' on a framing error and at 'perr' on a parity error."""
    odd = 1 if parity == "odd" else 0
    s = [f".cfg tick_div={half_div} data_pin=0 sample_pin=0 par_odd={odd}",
         f"wait:  iload={nbits} cond=hi0 goto=wait",
         "mid:   hold=1 cond=hi0 goto=wait",
         "bits:  hold=2 sample idec cond=iter_nz goto=bits"]
    if parity:
        # The sample is folded into parity at the END of the parity step, so
        # the check needs its own 1-cycle step (conds see registered state).
        # par==1 means odd number of ones in data+parity: that is an ERROR for
        # even parity and the GOOD case for odd parity.
        s.append("par:   hold=2 sample ps")
        if parity == "even":
            s.append("pchk:  cond=par goto=perr")
        else:
            s.append("pchk:  cond=par goto=stop")
            s.append("perr:  cond=halt")
    s += ["stop:  hold=2 cond=lo0 goto=ferr",
          "pushb: push " + ("cond=always goto=wait" if continuous else "cond=halt"),
          "ferr:  cond=halt"]
    if parity == "even":
        s.append("perr:  cond=halt")
    return "\n".join(s) + "\n"


def spi_master(mode, half_div, lsb_first=False):
    """Full-duplex SPI master, MSB first, CS (p3) held low across all bytes
    queued in the TX FIFO. half_div = clocks per half SCK period."""
    cpol, cpha = mode >> 1 & 1, mode & 1
    a_lvl = "H" if (cpol ^ cpha) else "L"
    b_lvl = "L" if (cpol ^ cpha) else "H"
    idle = "H" if cpol else "L"
    idle_out = (1 << 3) | (cpol << 0)
    idle_oe = 0b1011
    return f""".cfg tick_div={half_div} data_pin=1 sample_pin=2 idle={idle_out | idle_oe << 4:#x}
first: p0={idle} p1=K p3=L pop iload=8
bitA:  p0={a_lvl} p1=K p3=L shift sample {'' if lsb_first else 'msb'} hold=1
bitB:  p0={b_lvl} p1=K p3=L hold=1 idec cond=iter_nz goto=bitA
byte:  p0={idle} p1=K p3=L push hold=1 cond=txf_ne goto=first
done:  p0={idle} p1=K p3=H hold=1
end:   p0={idle} p1=K p3=H cond=halt
"""


def i2c_start(div, repeated=False):
    """START (or repeated START). div = clocks per quarter SCL period."""
    if repeated:
        return f""".cfg tick_div={div} data_pin=0 sample_pin=0 od_data=1 idle=0
r0:   p0=Z p1=L hold=1
r1:   p0=Z p1=Z cond=lo1 goto=r1
r2:   p0=K p1=K hold=1
r3:   p0=L p1=K hold=1
r4:   p0=K p1=L hold=1
end:  p0=K p1=K cond=halt
"""
    return f""".cfg tick_div={div} data_pin=0 sample_pin=0 od_data=1 idle=0
s0:   p0=L p1=K hold=1
s1:   p0=K p1=L hold=1
end:  p0=K p1=K cond=halt
"""


def i2c_write_bytes(div):
    """Write the bytes in the TX FIFO with ACK checking and arbitration
    detection.  Halts at 'end' normally, 'nack' on NACK, 'arb' on lost
    arbitration (read the lane status pc field)."""
    return f""".cfg tick_div={div} data_pin=0 sample_pin=0 od_data=1 idle=0
byte:  p0=K p1=L pop iload=8
setup: p0=H p1=L shift msb hold=1
rel:   p0=K p1=Z cond=lo1 goto=rel
high:  p0=K p1=K hold=2 cond=mismatch goto=arb
low:   p0=K p1=L hold=1 idec cond=iter_nz goto=setup
ackl:  p0=Z p1=L hold=2
ackr:  p0=K p1=Z cond=lo1 goto=ackr
ackh:  p0=K p1=K hold=2 cond=hi0 goto=nack
ackd:  p0=K p1=L hold=1 cond=txf_ne goto=byte
end:   p0=Z p1=L cond=halt
nack:  p0=K p1=K cond=halt
arb:   p0=Z p1=Z cond=halt
"""


def i2c_read_bytes(div):
    """Read as many bytes as there are dummy bytes in the TX FIFO; ACK all but
    the last.  Received bytes are in the RX FIFO (MSB first)."""
    return f""".cfg tick_div={div} data_pin=0 sample_pin=0 od_data=1 idle=0
byte:  p0=Z p1=L pop iload=8
rel:   p0=Z p1=Z cond=lo1 goto=rel
high:  p0=K p1=K hold=2 sample msb
low:   p0=K p1=L hold=2 idec cond=iter_nz goto=rel
store: p0=K p1=L push cond=txf_ne goto=ack
nack:  p0=Z p1=L hold=2 cond=always goto=clk
ack:   p0=L p1=L hold=2
clk:   p0=K p1=Z cond=lo1 goto=clk
clkh:  p0=K p1=K hold=2
clkl:  p0=K p1=L hold=1 cond=txf_ne goto=byte
end:   p0=Z p1=L cond=halt
"""


def i2c_stop(div):
    return f""".cfg tick_div={div} data_pin=0 sample_pin=0 od_data=1 idle=0
s0:   p0=L p1=L hold=1
s1:   p1=Z p0=K cond=lo1 goto=s1
s2:   p0=K p1=K hold=1
s3:   p0=Z p1=K hold=2
end:  p0=Z p1=Z cond=halt
"""


USB_J_IDLE = 0x32      # idle: D+ low, D- high, both driven (out=0b10, oe=0b11)


def _line_stream(bit_clocks, pins, cfg, eop_steps):
    """Zero-overhead bit streamer.  Bit time = bit_clocks lane clocks
    (TICK_DIV=1).  Every FIFO byte is 8 line levels, LSB first.  The pop for
    the NEXT byte happens inside the first bit step of that byte, so byte
    boundaries add no clock: the bit grid stays exact for a whole packet.
    The LAST byte is detected by an empty FIFO right after its pop and is
    followed by `eop_steps`.  (Packets are front-padded with idle levels by
    the host so they are a whole number of bytes.)"""
    h, n = pins, bit_clocks
    return f""".cfg {cfg}
first:  {h} pop shift iload=7 cond=txf_ne goto=rest
lrest:  p0=K p1=K hold={n - 1}
lloop:  {h} shift hold={n} idec cond=iter_nz goto=lloop
{eop_steps}rest:   p0=K p1=K hold={n - 1}
loop:   {h} shift hold={n} idec cond=iter_nz goto=loop
first2: {h} pop shift iload=7 cond=txf_ne goto=rest
lrest2: p0=K p1=K hold={n - 1} cond=always goto=lloop
"""


def usb_ls_packet(bit_clocks=40):
    """USB low-speed transmit of a pre-encoded (stuffed+NRZI, front-padded)
    level stream; then EOP = SE0 x2 bit times + J x1.  p0 = D+, p1 = D-
    (complement pin).  Level 1 = K, 0 = J."""
    n = bit_clocks
    eop = f"""eop:    p0=L p1=L hold={2 * n}
jst:    p0=L p1=H hold={n}
end:    p0=L p1=H cond=halt
"""
    return _line_stream(n, "p0=H p1=H",
                        f"tick_div=1 data_pin=0 comp_pin=1 comp_en=1 idle={USB_J_IDLE:#x}", eop)


def manchester_tx(half_clocks=3):
    """10BASE-T line-level transmit: host expands each bit to two half-bit
    levels (IEEE 802.3: 1 = low->high); the lane plays one half-bit per
    `half_clocks`; ends with TP_IDL (line high)."""
    h = half_clocks
    eop = f"""tpidl:  p0=H hold={4 * h}
end:    p0=H cond=halt
"""
    return _line_stream(h, "p0=H", "tick_div=1 data_pin=0 idle=0x11", eop)


def ps2_tx(tick):
    """PS/2 device->host: open-drain DATA (p0) and CLK (p1); frame = start 0,
    8 data LSB first, odd parity (parity slot), stop 1.  tick = quarter of a
    clock period; data changes while CLK is high, host samples on the falling
    edge.  A protocol with no dedicated hardware support anywhere in the chip."""
    return f""".cfg tick_div={tick} data_pin=0 od_data=1 par_odd=1 idle=0
pre:   p0=Z p1=Z pop iload=8
a0:    p0=L p1=Z hold=1
b0:    p0=K p1=L hold=2
c0:    p0=K p1=Z hold=1
ad:    p0=H p1=Z shift hold=1 idec
bd:    p0=K p1=L hold=2
cd:    p0=K p1=Z hold=1 cond=iter_nz goto=ad
ap:    p0=H p1=Z ps hold=1
bp:    p0=K p1=L hold=2
cp:    p0=K p1=Z hold=1
as:    p0=Z p1=Z hold=1
bs:    p0=K p1=L hold=2
cs:    p0=K p1=Z hold=1 cond=txf_ne goto=pre
end:   p0=Z p1=Z cond=halt
"""


def noc_link_tx():
    """Serial NoC-style link sender with a 4-phase valid/ready handshake:
    p0 = VALID (out), p1 = DATA (out), p2 = READY (in).  Each FIFO byte is a
    8-bit flit sent LSB first, one bit per handshake."""
    return """.cfg tick_div=1 data_pin=1 idle=0x30
pre:   p0=L p1=K p2=Z pop iload=8
setd:  p0=L p1=H shift hold=1
val:   p0=H p1=K p2=Z cond=lo2 goto=val
rtz:   p0=L p1=K p2=Z cond=hi2 goto=rtz
nxt:   p0=L p1=K idec cond=iter_nz goto=setd
more:  p0=L p1=K cond=txf_ne goto=pre
end:   p0=L p1=K cond=halt
"""


def uart_break(div, bit_times=12):
    """TX a BREAK: line held low for `bit_times` bit times (<=255), then idle."""
    return f""".cfg tick_div={div} data_pin=0 idle=0x11
brk:   p0=L hold={bit_times}
idl:   p0=H hold=2
end:   p0=H cond=halt
"""


def spi_slave(mode):
    """SPI SLAVE, MSB first.  Pins: p0 SCK(in) p1 MISO(out) p2 MOSI(in) p3 CS(in).
    Serves the bytes queued in the TX FIFO (MISO) and pushes received bytes to
    the RX FIFO; ends when CS rises after the last queued byte."""
    cpol, cpha = mode >> 1 & 1, mode & 1
    lead, trail = 1 - cpol, cpol
    wl = "lo0" if lead else "hi0"            # loop while SCK != leading level
    wt = "lo0" if trail else "hi0"
    if cpha == 0:
        return f""".cfg tick_div=1 data_pin=1 sample_pin=2 idle=0
idle:  cond=hi3 goto=idle
first: p1=H pop shift msb iload=8
wl:    p1=K cond={wl} goto=wl
samp:  p1=K sample msb idec cond=iter_z goto=bend
wt:    p1=K cond={wt} goto=wt
nxt:   p1=H shift msb cond=always goto=wl
bend:  p1=K push cond=txf_ne goto=wt2
fin:   p1=Z cond=lo3 goto=fin
done:  p1=Z cond=halt
wt2:   p1=K cond={wt} goto=wt2
nb:    p1=H pop shift msb iload=8 cond=always goto=wl
"""
    return f""".cfg tick_div=1 data_pin=1 sample_pin=2 idle=0
idle:  cond=hi3 goto=idle
first: p1=Z pop iload=8
wl:    p1=K cond={wl} goto=wl
sh:    p1=H shift msb
wt:    p1=K cond={wt} goto=wt
samp:  p1=K sample msb idec cond=iter_nz goto=wl
bend:  p1=K push cond=txf_ne goto=nb
fin:   p1=Z cond=lo3 goto=fin
done:  p1=Z cond=halt
nb:    p1=K pop iload=8 cond=always goto=wl
"""


JTAG_IDLE = 0x72      # TCK=0 TMS=1 TDI=0, p0..p2 driven


def jtag_tms(h):
    """Stream FIFO bytes (LSB first) onto TMS, one TCK pulse each; TDI=0."""
    return f""".cfg tick_div={h} data_pin=1 sample_pin=3 idle={JTAG_IDLE:#x}
pre:  p0=L p1=K p2=L pop iload=8
a:    p0=L p1=H p2=L shift hold=1
b:    p0=H p1=K p2=L hold=1 idec cond=iter_nz goto=a
more: p0=L p1=K p2=L cond=txf_ne goto=pre
end:  p0=L p1=K p2=L cond=halt
"""


def jtag_data(h):
    """Shift FIFO bytes onto TDI (LSB first) while capturing TDO into the RX
    FIFO; TMS=0 except on the very last bit of the last byte (TMS=1 -> Exit1).
    The last byte is recognised by an empty FIFO right after its pop."""
    return f""".cfg tick_div={h} data_pin=2 sample_pin=3 idle={JTAG_IDLE:#x}
pre:  p0=L p1=L p2=K pop iload=7 cond=txf_ne goto=n0
la:   p0=L p1=L p2=H shift hold=1 sample
lb:   p0=H p1=L p2=K hold=1 idec cond=iter_nz goto=la
lA:   p0=L p1=H p2=H shift hold=1 sample
lB:   p0=H p1=H p2=K hold=1 push
lend: p0=L p1=H p2=K cond=halt
n0:   p0=L p1=L p2=H shift hold=1 sample
n1:   p0=H p1=L p2=K hold=1 idec cond=iter_nz goto=n0
nA:   p0=L p1=L p2=H shift hold=1 sample
nB:   p0=H p1=L p2=K hold=1 push cond=always goto=pre
"""


def onewire_reset():
    """480us reset low, sample presence at 70us (RX byte: bit7 = 0 -> present)."""
    return """.cfg tick_div=120 data_pin=0 sample_pin=0 od_data=1 idle=0
rst:  p0=L hold=240
rel:  p0=Z hold=35 sample
tail: p0=Z hold=205 push
end:  p0=Z cond=halt
"""


def onewire_write():
    return """.cfg tick_div=60 data_pin=0 sample_pin=0 od_data=1 idle=0
pre:  p0=Z pop iload=8
lo:   p0=L hold=6
bit:  p0=H shift hold=52 idec
rcv:  p0=Z hold=2 cond=iter_nz goto=lo
more: p0=Z cond=txf_ne goto=pre
end:  p0=Z cond=halt
"""


def onewire_read():
    """One byte per dummy byte queued in the TX FIFO, LSB first."""
    return """.cfg tick_div=60 data_pin=0 sample_pin=0 od_data=1 idle=0
pre:  p0=Z pop iload=8
lo:   p0=L hold=3
rel:  p0=Z hold=9 sample
slot: p0=Z hold=48 idec cond=iter_nz goto=lo
done: p0=Z push cond=txf_ne goto=pre
end:  p0=Z cond=halt
"""


def can_tx(bit_clocks=60, sample_pct=75):
    """CAN transmitter with per-bit bit-error/arbitration monitoring.
    p0 = TX (push-pull, recessive = 1), p1 = RX (bus level from the transceiver).
    Host provides the stuffed SOF..CRC bit stream front-padded with recessive
    bits to whole bytes, then ONE final tail byte (0xFF: CRC delimiter, ACK
    slot, ACK delimiter, 5 EOF bits).  Every bit before the tail is compared
    with the bus at the sample point (mismatch -> halt at 'err': lost
    arbitration or bit error, the host classifies by how many bytes were
    consumed).  The tail byte is sent unchecked and its samples are returned
    in the RX FIFO: tail bit 1 is the ACK slot (0 = acknowledged)."""
    n = bit_clocks
    d1 = n * sample_pct // 100 - 1          # clocks before the sample point
    rest = n - d1 - 1
    return f""".cfg tick_div=1 data_pin=0 sample_pin=1 idle=0x11
f:    p0=H pop shift iload=7 cond=txf_ne goto=a0
l0:   p0=K hold={n - 1}
ll:   p0=H shift sample hold={n} idec cond=iter_nz goto=ll
lp:   p0=K push
end:  p0=K cond=halt
a0:   p0=K hold={d1 - 1}
b0:   p0=K hold=1 cond=mismatch goto=err
c0:   p0=K hold={rest}
a:    p0=H shift hold={d1}
b:    p0=K hold=1 cond=mismatch goto=err
c:    p0=K hold={rest} idec cond=iter_nz goto=a
f2:   p0=H pop shift iload=7 cond=txf_ne goto=a0
l0b:  p0=K hold={n - 1} cond=always goto=ll
err:  p0=K cond=halt
"""


SWD_IDLE = 0x32       # SWCLK low, SWDIO high, both driven


def swd_out(h):
    """Generic SWD bit stream: FIFO bytes onto SWDIO (LSB first), one SWCLK
    pulse per bit (line reset, JTAG-to-SWD switch sequence, idle clocks)."""
    return f""".cfg tick_div={h} data_pin=1 sample_pin=1 idle={SWD_IDLE:#x}
pre:  p0=L p1=K pop iload=8
a:    p0=L p1=H shift hold=1
b:    p0=H p1=K hold=1 idec cond=iter_nz goto=a
more: p0=L p1=K cond=txf_ne goto=pre
end:  p0=L p1=K cond=halt
"""


def swd_read(h):
    """Read transaction.  FIFO: [request byte, d, d, d, d, d] (5 dummy bytes).
    Request out (8 bits), turnaround, then 40 samples -> 5 RX bytes (LSB first):
    ACK = first 3 bits, then 32 data bits + parity (+4 trailing idle clocks)."""
    return f""".cfg tick_div={h} data_pin=1 sample_pin=1 idle={SWD_IDLE:#x}
pre:  p0=L p1=K pop iload=8
a:    p0=L p1=H shift hold=1
b:    p0=H p1=K hold=1 idec cond=iter_nz goto=a
ta:   p0=L p1=Z hold=1
tb:   p0=H p1=Z hold=1
rpre: p0=L p1=Z pop iload=8
ra:   p0=L p1=Z sample hold=1
rb:   p0=H p1=Z hold=1 idec cond=iter_nz goto=ra
rpsh: p0=L p1=Z push cond=txf_ne goto=rpre
end:  p0=L p1=H cond=halt
"""


def swd_write(h):
    """Write transaction.  FIFO: [request byte, data b0..b3, b4] where b4 holds
    the parity bit (bit 0) and zeros (idle clocks).  Request out, turnaround,
    3 ACK samples (-> 1 RX byte, ACK in bits 7:5), turnaround, 40 data bits."""
    return f""".cfg tick_div={h} data_pin=1 sample_pin=1 idle={SWD_IDLE:#x}
pre:  p0=L p1=K pop iload=8
a:    p0=L p1=H shift hold=1
b:    p0=H p1=K hold=1 idec cond=iter_nz goto=a
ta:   p0=L p1=Z hold=1
tb:   p0=H p1=Z hold=1
ack0: p0=L p1=Z iload=3
ackA: p0=L p1=Z sample hold=1
ackB: p0=H p1=Z hold=1 idec cond=iter_nz goto=ackA
apsh: p0=L p1=Z push
tc:   p0=L p1=Z hold=1
td:   p0=H p1=Z hold=1
dpre: p0=L p1=H pop iload=8
da:   p0=L p1=H shift hold=1
db:   p0=H p1=K hold=1 idec cond=iter_nz goto=da
dmo:  p0=L p1=K cond=txf_ne goto=dpre
end:  p0=L p1=K cond=halt
"""


def uart_tx9(div, stop=1):
    """9-bit UART TX (no parity; the 9th bit is e.g. an address mark).  FIFO
    holds PAIRS: [low 8 bits, high byte] - bit 0 of the second byte is bit 9."""
    return f""".cfg tick_div={div} data_pin=0 idle=0x11
pre:   p0=H pop iload=8
start: p0=L hold=1
bits:  p0=L shift hold=1 idec cond=iter_nz goto=bits
b9:    p0=L pop shift hold=1
stop:  p0=H hold={stop} cond=txf_ne goto=pre
end:   p0=H cond=halt
"""


def uart_rx9(half_div, continuous=True):
    """9-bit UART RX: pushes TWO bytes per frame: the low 8 bits, then a byte
    whose bit 7 is the 9th bit.  Halts at 'ferr' on a framing error."""
    return f""".cfg tick_div={half_div} data_pin=0 sample_pin=0
wait:  iload=8 cond=hi0 goto=wait
mid:   hold=1 cond=hi0 goto=wait
bits:  hold=2 sample idec cond=iter_nz goto=bits
lo8:   push
b9:    hold=2 sample
stop:  hold=2 cond=lo0 goto=ferr
hi:    push {"cond=always goto=wait" if continuous else "cond=halt"}
ferr:  cond=halt
"""


def can_rx_listen(bit_clocks=60, sample_pct=75):
    """CAN LISTEN-ONLY receiver: hard-syncs on SOF (RX = p1 falling) and
    captures the raw bit stream at the sample point, 8 bits per RX FIFO byte,
    first bit (SOF) in bit 0.  No ACK is generated (the lane cannot know the ACK
    slot position); software destuffs, checks CRC-15 and parses.  Runs until the
    host aborts it."""
    n = bit_clocks
    sp = n * sample_pct // 100
    return f""".cfg tick_div=1 data_pin=0 sample_pin=1
wait:  iload=7 cond=hi1 goto=wait
d0:    hold={sp - 5}
s0:    hold=1 sample
rn:    hold={n - 1}
sn:    hold=1 sample idec cond=iter_nz goto=rn
psh:   hold={n - 2} push
ar:    iload=7
s1:    hold=1 sample cond=always goto=rn
"""
