"""Programs for the WIDE lane (lanex).  Pad convention used by the tests: lane X
pin k is routed to pad k (uio[k]) with PMX0 = 0x87654321.

  SPI dual/quad : p0 SCK, p1 CS (active low), p2..p5 IO0..IO3
  I2S           : p0 BCLK, p1 WS, p2 SD
  I2C target    : p0 SDA (open drain), p1 SCL (input)
"""


def spi_multi_write(width, half):
    """Dual (width=2) / quad (width=4) SPI WRITE: every FIFO byte is sent MSB
    first, `width` bits per SCK on IO0..IO(width-1).  CS held low for all bytes."""
    n = 8 // width
    ioh = " ".join(f"p{2 + i}=H" for i in range(width))
    iok = " ".join(f"p{2 + i}=K" for i in range(width))
    return f""".cfg tick_div={half} data_base=2 sample_base=2 idle_out=0x02 idle_oe=0x03
first: p0=L p1=L {ioh} pop iload={n}
a:     p0=L p1=L {iok} shift msb w{width} hold=1
b:     p0=H p1=L {iok} hold=1 idec cond=iter_nz goto=a
more:  p0=L p1=L {iok} cond=txf_ne goto=first
done:  p0=L p1=H cond=halt
"""


def spi_multi_read(width, half):
    """Dual/quad SPI READ: one dummy FIFO byte per byte to read; IO pins released,
    sampled just before each rising SCK edge; bytes land in the RX FIFO."""
    n = 8 // width
    return f""".cfg tick_div={half} data_base=2 sample_base=2 idle_out=0x02 idle_oe=0x03
first: p0=L p1=L pop iload={n}
a:     p0=L p1=L sample msb w{width} hold=1
b:     p0=H p1=L hold=1 idec cond=iter_nz goto=a
psh:   p0=L p1=L push cond=txf_ne goto=first
done:  p0=L p1=H cond=halt
"""


def i2s_tx(half):
    """I2S master transmitter, 16-bit stereo.  FIFO: L hi, L lo, R hi, R lo, ...
    BCLK half period = `half` clocks (>=3).  WS flips one BCLK before each MSB
    (standard I2S); a dummy BCLK cycle first provides that lead-in."""
    H = half
    s = [f".cfg tick_div=1 data_base=2 idle_out=0x02 idle_oe=0x07",
         f"lead:  p0=L p1=L p2=L hold={H}",
         f"leadb: p0=H p1=K p2=K hold={H}"]
    for c, (w, wn) in (("l", ("L", "H")), ("r", ("H", "L"))):
        s += [f"{c}a1:  p0=L p1={w} p2=H pop shift msb hold={H}",
              f"{c}b1a: p0=H p1=K p2=K iload=7",
              f"{c}b1b: p0=H p1=K p2=K hold={H - 1}",
              f"{c}la:  p0=L p1=K p2=H shift msb hold={H}",
              f"{c}lb:  p0=H p1=K p2=K hold={H} idec cond=iter_nz goto={c}la",
              f"{c}a9:  p0=L p1=K p2=H pop shift msb hold={H}",
              f"{c}b9a: p0=H p1=K p2=K iload=6",
              f"{c}b9b: p0=H p1=K p2=K hold={H - 1}",
              f"{c}la2: p0=L p1=K p2=H shift msb hold={H}",
              f"{c}lb2: p0=H p1=K p2=K hold={H} idec cond=iter_nz goto={c}la2",
              f"{c}a16: p0=L p1={wn} p2=H shift msb hold={H}",
              f"{c}b16: p0=H p1=K p2=K hold={H}" + (" cond=txf_ne goto=la1" if c == "r" else "")]
    s.append("end:   p0=L p1=K p2=K cond=halt")
    return "\n".join(s) + "\n"


def i2s_rx(half):
    """I2S master receiver (we drive BCLK and WS, the codec drives SD on p2).
    Two RX FIFO bytes per sample (hi, lo), left then right; runs until aborted."""
    H = half
    s = [f".cfg tick_div=1 data_base=2 sample_base=2 idle_out=0x02 idle_oe=0x03",
         f"lead:  p0=L p1=L hold={H}",
         f"leadb: p0=H p1=K hold={H}"]
    for c, (w, wn) in (("l", ("L", "H")), ("r", ("H", "L"))):
        for half_i, (first, last_ws) in enumerate((("", w), ("", wn))):
            pre = f"{c}{half_i}"
            ws_first = w
            ws_last = w if half_i == 0 else wn
            s += [f"{pre}a1:  p0=L p1={ws_first} sample msb hold={H}",
                  f"{pre}b1a: p0=H p1=K iload=6",
                  f"{pre}b1b: p0=H p1=K hold={H - 1}",
                  f"{pre}la:  p0=L p1=K sample msb hold={H}",
                  f"{pre}lb:  p0=H p1=K hold={H} idec cond=iter_nz goto={pre}la",
                  f"{pre}a8:  p0=L p1={ws_last} sample msb hold={H}",
                  f"{pre}b8:  p0=H p1=K hold={H} push" + (" cond=always goto=l0a1" if (c == "r" and half_i == 1) else "")]
    return "\n".join(s) + "\n"


def _i2c_front(addr7):
    return f""".cfg tick_div=1 data_base=0 sample_base=0 od_data=1 const={addr7 << 1} ev0_pin=0 ev0_edge=fall ev0_qual=1 ev0_qpin=1 ev0_qlevel=1 ev1_pin=0 ev1_edge=rise ev1_qual=1 ev1_qpin=1 ev1_qlevel=1
idle:  p0=Z cond=nev0 goto=idle
addr:  ldc iload=7 evclr=ev0+ev1
aw0:   cond=hi1 goto=aw0
aw1:   cond=lo1 goto=aw1
acmp:  shift msb cond=mismatch goto=nomatch
aw2:   cond=hi1 goto=aw2
adec:  idec cond=iter_nz goto=aw1
rw1:   cond=lo1 goto=rw1
"""


_I2C_NOMATCH = """nomatch: p0=Z
nm1:   cond=ev0 goto=addr
nm2:   cond=ev1 goto=idle
nm3:   cond=always goto=nm1
"""


def i2c_target_write(addr7):
    """I2C TARGET, write-only: ACKs its address (R/W=0) and every data byte,
    pushes received bytes to the RX FIFO, handles STOP and repeated START.
    A read request (R/W=1) or another address is NOT acknowledged."""
    return _i2c_front(addr7) + """rwb:   sample msb cond=hi0 goto=nomatch
rw2:   cond=hi1 goto=rw2
ack1:  p0=L
ack2:  p0=K cond=lo1 goto=ack2
ack3:  p0=K cond=hi1 goto=ack3
rel:   p0=Z iload=8 evclr=ev0+ev1
b1:    cond=lo1 goto=b1
bs:    sample msb idec
bw:    cond=lo1 goto=chk
bw2:   cond=ev1 goto=idle
bw3:   cond=always goto=bw
chk:   cond=ev0 goto=addr
chk2:  cond=iter_nz goto=b1
bend:  push cond=always goto=ack1
""" + _I2C_NOMATCH


def i2c_target_read(addr7):
    """I2C TARGET, read-only: ACKs its address (R/W=1) and serves bytes from the
    TX FIFO until the controller NACKs; handles STOP / repeated START.  A write
    request or another address is NOT acknowledged."""
    return _i2c_front(addr7) + """rwb:   sample msb cond=lo0 goto=nomatch
rw2:   cond=hi1 goto=rw2
ack1:  p0=L
ack2:  p0=K cond=lo1 goto=ack2
ack3:  p0=K cond=hi1 goto=ack3
rel:   p0=Z pop iload=8 evclr=ev0+ev1
bd:    p0=H shift msb
bh:    p0=K cond=lo1 goto=bh
bw:    p0=K cond=hi1 goto=bw
bl:    p0=K idec cond=iter_nz goto=bd
rl:    p0=Z
ma1:   cond=lo1 goto=ma1
ma2:   cond=hi0 goto=done
ma3:   cond=hi1 goto=ma3
ma4:   cond=always goto=rel
done:  cond=ev0 goto=addr
dn2:   cond=ev1 goto=idle
dn3:   cond=always goto=done
""" + _I2C_NOMATCH
