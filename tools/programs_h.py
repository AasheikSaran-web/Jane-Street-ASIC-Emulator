"""HOLD-OUT protocols: none of these was considered when the hardware was designed.
They are built from the existing lanes only (no RTL change) to test that the
hardware is protocol-agnostic."""


def ws2812():
    """WS2812 LED chain (800 kHz, 75 clocks/bit @60 MHz): bit = pulse WIDTH.
    High 24 clocks (T0H) then the data bit keeps the pin high for 24 more (T1H=48)."""
    return """.cfg tick_div=1 data_pin=0 idle=0x10
pre:  p0=L pop iload=8
a:    p0=H hold=24
b:    p0=H shift msb hold=24
c:    p0=L hold=27 idec cond=iter_nz goto=a
more: p0=L cond=txf_ne goto=pre
rl:   p0=L iload=15
rst:  p0=L hold=250 idec cond=iter_nz goto=rst
end:  p0=L cond=halt
"""


def lcd44780(rs):
    """HD44780 character LCD, 4-bit bus.  Pins: p0 RS, p1 E, p2..p5 = D4..D7 (wide lane).
    Each FIFO byte is two nibbles (high first) with an E pulse; fixed RS per run."""
    r = "H" if rs else "L"
    return f""".cfg tick_div=1 data_base=2 idle_out=0x00 idle_oe=0x3F
first: p0={r} p1=L p2=H p3=H p4=H p5=H pop iload=2
a:     p0=K p1=L p2=K p3=K p4=K p5=K shift msb w4 hold=3
e1:    p0=K p1=H p2=K p3=K p4=K p5=K hold=16
e0:    p0=K p1=L p2=K p3=K p4=K p5=K hold=11 idec cond=iter_nz goto=a
gl:    p0=K p1=L iload=15
gap:   p0=K p1=L hold=250 idec cond=iter_nz goto=gap
more:  p0=K p1=L cond=txf_ne goto=first
end:   p0=K p1=L cond=halt
"""


def pdm_capture(half):
    """PDM microphone: we drive CLK (p0), sample 1-bit DATA (p1), 8 bits per RX byte, until aborted."""
    return f""".cfg tick_div={half} data_pin=0 sample_pin=1 idle=0x10
ld:   p0=L iload=8
a:    p0=L sample hold=1
b:    p0=H hold=1 idec cond=iter_nz goto=a
psh:  p0=H push cond=always goto=ld
"""


def autobaud_measure():
    """Autobaud on a 0x55 sync byte: time from the start-bit falling edge to the 4th later falling
    edge = 8 bit times, so the +-2 clock measurement error is divided by 8.  Result (clocks) in CSR 6;
    bit time = result / 8.  (wide lane, generic timer-capture step)"""
    return """.cfg tick_div=1 data_base=0 sample_base=0
w1:   cond=hi0 goto=w1
t0:   cap
r1:   cond=lo0 goto=r1
f1:   cond=hi0 goto=f1
r2:   cond=lo0 goto=r2
f2:   cond=hi0 goto=f2
r3:   cond=lo0 goto=r3
f3:   cond=hi0 goto=f3
r4:   cond=lo0 goto=r4
f4:   cond=hi0 goto=f4
t1:   cap
end:  cond=halt
"""


def pulse_width(high=True):
    """Measure the width of one pulse (high or low) on p0 in clocks (CSR 6).  (wide lane)"""
    a, b = ("lo0", "hi0") if high else ("hi0", "lo0")
    return f""".cfg tick_div=1 data_base=0 sample_base=0
w1:   cond={a} goto=w1
t0:   cap
w2:   cond={b} goto=w2
t1:   cap
end:  cond=halt
"""
