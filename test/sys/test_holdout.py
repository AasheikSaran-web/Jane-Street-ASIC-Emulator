"""HOLD-OUT protocols (not considered when the RTL was designed), built from the
existing lanes with NO RTL change.  Each is checked by an independent model that
enforces the real device's timing limits."""
import math
import random

import cocotb

import programs as P
import programs_h as H
from chiplib import *
from protocol_models import UartMonitor
from test_wide import setup, xrun


# ----------------------------------------------------------------- WS2812
class Ws2812Decoder:
    """Pulse-width decoder with datasheet limits (T0H 0.4us, T1H 0.8us, +-150 ns, bit 1.25 us,
    reset >= 50 us low)."""

    def __init__(self):
        self.prev, self.t, self.rise, self.lowrun = 1, 0, None, 0     # pads read 1 for one clock before idle takes effect
        self.bits, self.words, self.errors, self.periods = [], [], [], []
        self.last_rise = None

    def feed(self, v):
        t, self.t = self.t, self.t + 1
        if v and not self.prev:
            self.rise = t
            if self.last_rise is not None and self.lowrun < 300:
                self.periods.append(t - self.last_rise)
            self.last_rise = t
            self.lowrun = 0
        elif not v and self.prev and self.rise is not None:
            hi = t - self.rise
            bit = 1 if hi > 36 else 0
            target = 48 if bit else 24
            if abs(hi - target) > 9:
                self.errors.append(f"T{bit}H={hi} clocks (limit {target}+-9)")
            self.bits.append(bit)
        if not v:
            self.lowrun += 1
            if self.lowrun == 3000 and self.bits:                 # reset latch (50 us)
                b = self.bits
                self.words += [sum(b[i + k] << (23 - k) for k in range(24)) for i in range(0, len(b) - 23, 24)]
                self.bits = []
        self.prev = v


@cocotb.test()
async def holdout_ws2812_led_chain(dut):
    c = Chip(dut)
    await c.start()
    leds = [0x112233, 0xFF0000, 0x00FF00, 0x0000FF, 0xA5A5A5]          # GRB words
    data = [b for w in leds for b in (w >> 16 & 255, w >> 8 & 255, w & 255)]
    await c.load(0, H.ws2812())
    dec = Ws2812Decoder()
    c.observers.append(lambda ch: dec.feed(ch.uio(0)))
    for b in data[:4]:
        await c.push(0, b)
    rest = data[4:]
    await c.start_lane(0)
    while rest:
        st = await c.status(0)
        if status_txcount(st) < 3:
            await c.push(0, rest.pop(0))
    await c.wait_done(0, gap=60)
    await c.idle(3500)
    c.observers.clear()
    assert dec.words == leds, f"{[hex(w) for w in dec.words]} != {[hex(w) for w in leds]}"
    assert not dec.errors, dec.errors[:3]
    # datasheet: 1.25 us +-600 ns; byte boundaries add 2 clocks (33 ns) because of the pop/refill steps
    assert all(75 <= p <= 78 for p in dec.periods), f"bit period {sorted(set(dec.periods))}"
    dut._log.info("HOLD-OUT WS2812: 5 LEDs (120 bits) decoded, every pulse within +-150 ns of T0H/T1H, 1.25 us period, "
                  "50 us reset latch - data-dependent PULSE WIDTH done with the existing shift step")


# -------------------------------------------------------------- HD44780 LCD
class Hd44780:
    def __init__(self):
        self.t, self.pe = 0, 1
        self.e_rise = self.e_fall = None
        self.dchg = -100
        self.pd = 0
        self.nibs, self.bytes, self.errors = [], [], []
        self.ddram, self.addr, self.inc = [0x20] * 128, 0, 1

    def feed(self, rs, e, d):
        t, self.t = self.t, self.t + 1
        if d != self.pd:
            self.dchg = t
            self.pd = d
        if e and not self.pe:
            if self.e_rise is not None and t - self.e_rise < 30:
                self.errors.append(f"E cycle {t - self.e_rise} clocks < 30 (500 ns)")
            self.e_rise = t
        if not e and self.pe and self.e_rise is not None:
            if t - self.e_rise < 14:
                self.errors.append(f"E high {t - self.e_rise} clocks < 14 (230 ns)")
            if t - self.dchg < 5:
                self.errors.append(f"data setup {t - self.dchg} clocks < 5 (80 ns)")
            self.nibs.append((rs, d))
            if len(self.nibs) == 2:
                (r0, hi), (r1, lo) = self.nibs
                if r0 != r1:
                    self.errors.append("RS changed between nibbles")
                self._exec(r0, hi << 4 | lo)
                self.nibs = []
        self.pe = e

    def _exec(self, rs, b):
        self.bytes.append((rs, b))
        if rs:
            self.ddram[self.addr & 127] = b
            self.addr += self.inc
        elif b == 0x01:
            self.ddram, self.addr = [0x20] * 128, 0
        elif b & 0x80:
            self.addr = b & 0x7F
        elif b & 0xFC == 0x04:
            self.inc = 1 if b & 2 else -1


@cocotb.test()
async def holdout_hd44780_lcd_4bit(dut):
    c = Chip(dut)
    await c.start()
    await setup(c)
    lcd = Hd44780()
    script = [(0, [0x33, 0x32, 0x28, 0x0C, 0x06, 0x01]), (1, list(b"HELLO")), (0, [0xC0]), (1, list(b"WORLD"))]
    first = True
    for rs, bytes_ in script:
        await c.load_x(H.lcd44780(rs), chain=not first)
        if first:
            await c.idle(10)
            c.observers.append(lambda ch: lcd.feed(ch.uio(0), ch.uio(1), sum(ch.uio(2 + i) << i for i in range(4))))
        first = False
        await xrun(c, tx=bytes_)
    await c.idle(100)
    c.observers.clear()
    sent = [(rs, b) for rs, bs in script for b in bs]
    assert lcd.bytes == sent, f"{lcd.bytes} != {sent}"
    assert not lcd.errors, lcd.errors[:3]
    assert bytes(lcd.ddram[0:5]) == b"HELLO" and bytes(lcd.ddram[0x40:0x45]) == b"WORLD"
    dut._log.info("HOLD-OUT HD44780 (4-bit parallel bus + strobe): init sequence, 'HELLO' on line 1, 'WORLD' on line 2; "
                  "E width/cycle and data setup meet the datasheet - the 4-bit shifter was built for SPI, not LCDs")


# ------------------------------------------------------------- PDM microphone
@cocotb.test()
async def holdout_pdm_microphone_capture(dut):
    c = Chip(dut)
    await c.start()
    N = 2400
    acc, bits, sig = 0.0, [], []
    for n in range(N):
        x = 0.6 * math.sin(2 * math.pi * n / 300.0)
        sig.append(x)
        bit = 1 if acc + x >= 0 else 0                         # first-order sigma-delta
        acc += x - (1.0 if bit else -1.0)
        bits.append(bit)
    await c.load(0, H.pdm_capture(12))                           # 2.5 MHz clock
    st = {"i": 0, "pc": 0, "data": 1}

    def obs(ch):
        clk = ch.uio(0)
        if clk and not st["pc"]:
            st["data"] = bits[st["i"]] if st["i"] < N else 0
            st["i"] += 1
        st["pc"] = clk
        ch.ext_drive(1, st["data"])

    c.observers.append(obs)
    await c.start_lane(0)
    got = []
    for _ in range(4000):
        s = await c.status(0)
        for _ in range(status_rxcount(s)):
            got.append(await c.pop(0))
        if len(got) * 8 >= N - 16:
            break
    c.observers.clear()
    c.ext_drive(1, None)
    await c.lane_write(0, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    rx = [(b >> i) & 1 for b in got for i in range(8)]
    off = next((k for k in range(4) if rx[k:k + 2000] == bits[:2000]), None)
    assert off is not None, "PDM stream not bit-exact at any alignment"
    # decimate (box filter 64) and compare with the original tone
    dec = [sum(rx[off + k:off + k + 64]) / 32 - 1 for k in range(0, 2000 - 64, 64)]
    ref = [sum(sig[k:k + 64]) / 64 for k in range(0, 2000 - 64, 64)]
    num = sum(a * b for a, b in zip(dec, ref))
    den = math.sqrt(sum(a * a for a in dec) * sum(b * b for b in ref))
    assert num / den > 0.98, f"decimated tone correlation {num / den:.3f}"
    dut._log.info(f"HOLD-OUT PDM microphone: {len(rx)} bits captured bit-exactly at 2.5 MHz (alignment offset {off}), "
                  f"decimated tone correlation {num / den:.3f}")


# --------------------------------------------------------------------- DMX512
@cocotb.test()
async def holdout_dmx512_break_mab_slots(dut):
    c = Chip(dut)
    await c.start()
    DIV = 240                                                   # 250 kbaud at 60 MHz
    slots = [0x00, 0x7F, 0x00, 0xFF, 0x55]                      # start code + 4 channels
    await c.load(0, P.uart_break(DIV, 25), chain=False)          # BREAK = 25 bit times = 100 us
    low = {"n": 0, "break": 0, "mab": 0, "state": "pre", "hi": 0}
    mon = UartMonitor(DIV, 8, None, 2)

    def obs(ch):
        v = ch.uio(0)
        if low["state"] == "pre":
            if v == 0:
                low["n"] += 1
            elif low["n"]:
                low["break"], low["state"], low["hi"] = low["n"], "mab", 1
        elif low["state"] == "mab":
            if v == 1:
                low["hi"] += 1
            mon.feed(v)
    c.observers.append(obs)
    await c.start_lane(0)
    await c.wait_done(0)
    await c.load(0, P.uart_tx(DIV, 8, None, 2), chain=True)       # 8N2 slots
    for b in slots[:4]:
        await c.push(0, b)
    await c.start_lane(0)
    await c.push(0, slots[4])
    await c.wait_done(0, gap=40)
    await c.idle(3 * DIV)
    c.observers.clear()
    assert low["break"] >= 88 * 60, f"BREAK {low['break'] / 60:.1f} us < 88 us"
    assert [f["byte"] for f in mon.frames] == slots, [f["byte"] for f in mon.frames]
    assert all(f["stop_ok"] for f in mon.frames) and not mon.timing_errors
    dut._log.info(f"HOLD-OUT DMX512: BREAK {low['break'] / 60:.0f} us (>=88), start code + 4 slots at 250 kbaud 8N2, "
                  "exact bit grid - assembled from the UART break/TX programs")


# --------------------------------------------- generic measurement: autobaud + pulse width
@cocotb.test()
async def holdout_autobaud_uart_unknown_rate(dut):
    """The chip is NOT told the baud rate: it measures the start bit of a 0x55 sync byte with the
    generic timer-capture step, derives the divider, then receives."""
    from protocol_models import uart_levels
    c = Chip(dut)
    await c.start()
    await setup(c)
    rng = random.Random(151)
    results = []
    for W in (26, 77, 521, 1250):                                  # clocks per bit, unknown to the chip
        await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        await c.load_x(H.autobaud_measure())
        await c.xwrite(R_CTRL, CTRL_START)
        sync = uart_levels([0x55], W, idle_bits=4)[:-3 * W] + [1] * (W)        # idle, sync frame, stop
        it = iter(sync)
        c.observers.append(lambda ch: ch.ext_drive(0, next(it, 1)))
        await c.idle(len(sync) + 40)
        st = await c.xwait_done()
        c.observers.clear()
        meas = await c.xread(6)
        assert abs(meas - 8 * W) <= 3, f"W={W}: measured {meas} for 8 bits"
        bit = round(meas / 8)
        # now receive real data at that (measured) rate on a 4-pin lane
        data = [rng.getrandbits(8) for _ in range(3)]
        await c.load(0, P.uart_rx(max(round(meas / 16), 1), 8, None, True))
        await c.start_lane(0)
        lv = uart_levels(data, W, 8, None, 1, gap_bits=1, idle_bits=3)
        it2 = iter(lv)
        c.observers.append(lambda ch: ch.ext_drive(0, next(it2, None)))
        await c.idle(len(lv) + 20)
        c.observers.clear()
        c.ext_drive(0, None)
        s = await c.status(0)
        got = [await c.pop(0) for _ in range(status_rxcount(s))]
        await c.lane_write(0, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        assert got == data, f"W={W}: received {got} != {data}"
        results.append((W, bit))
    dut._log.info(f"HOLD-OUT autobaud: unknown rates (clocks/bit, derived) {results}: the lane measured the start bit "
                  "with the generic capture timer, then UART RX decoded 3 bytes at each rate - no per-protocol hardware")


@cocotb.test()
async def holdout_pulse_width_measurement(dut):
    c = Chip(dut)
    await c.start()
    await setup(c)
    for high in (True, False):
        for W in (3, 60, 6000, 48000):                              # 50 ns .. 800 us
            await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
            await c.load_x(H.pulse_width(high))
            await c.xwrite(R_CTRL, CTRL_START)
            lv = ([0 if high else 1] * 60 + [1 if high else 0] * W + [0 if high else 1] * 60)
            it = iter(lv)
            c.observers.append(lambda ch: ch.ext_drive(0, next(it, 0 if high else 1)))
            await c.idle(len(lv) + 60)
            c.observers.clear()
            await c.xwait_done()
            meas = await c.xread(6)
            assert abs(meas - W) <= 2, f"{'high' if high else 'low'} pulse {W}: measured {meas}"
    dut._log.info("HOLD-OUT pulse-width measurement: high and low pulses from 50 ns to 800 us measured within +-2 clocks "
                  "(servo / ultrasonic echo / IR / DShot style receivers); 16-bit timer saturates at 1.09 ms")
