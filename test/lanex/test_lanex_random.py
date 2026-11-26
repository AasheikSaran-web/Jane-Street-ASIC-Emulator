"""Wide lane RTL vs golden model, cycle for cycle, on random microcode."""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from lanex_model import LaneXModel

SEEDS = int(os.environ.get("LANEX_SEEDS", 120))
SEED_BASE = int(os.environ.get("LANEX_SEED_BASE", 0))
CYCLES = int(os.environ.get("LANEX_CYCLES", 900))
WRITTEN = set()
MODEL = LaneXModel()      # shared: the RTL step table is not reset, so neither is the model's


def rand_word(rng):
    hold = rng.random() < 0.55
    w = rng.getrandbits(8) | rng.getrandbits(8) << 8
    w |= (rng.random() < 0.45) << 16 | rng.getrandbits(1) << 17 | (rng.random() < 0.4) << 18
    w |= hold << 19 | (rng.random() < 0.25) << 20 | (rng.random() < 0.3) << 21
    w |= rng.choice([0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19,
                     20, 20, 21, 22, 23, 24, 25, 26, 29, 31, 2, 4, 12]) << 22
    w |= rng.getrandbits(5) << 27
    w |= (rng.randint(0, 5) if hold else rng.getrandbits(8)) << 32
    w |= rng.getrandbits(2) << 40 | (rng.random() < 0.3) << 42 | rng.choice([0, 0, 1, 2, 3]) << 43
    w |= rng.getrandbits(2) << 45
    w |= (rng.random() < 0.15) << 47
    return w


async def tick(dut, model, we=0, re=0, addr=0, wdata=0, pin=0xFF):
    dut.we.value, dut.re.value, dut.addr.value, dut.wdata.value, dut.pin_in_raw.value = we, re, addr, wdata, pin
    await Timer(1, unit="ns")
    exp = model.read(addr)
    rv = dut.rdata.value
    if not rv.is_resolvable:
        assert (addr >> 5) & 3 in (1, 2) and (addr & 31, (addr >> 5) & 3) not in WRITTEN, f"X on rdata addr={addr:#x}"
    else:
        assert int(rv) == exp, f"rdata mismatch addr={addr:#x}: rtl={int(rv):#x} model={exp:#x}"
    if we and (addr >> 5) & 3 in (1, 2):
        WRITTEN.add((addr & 31, (addr >> 5) & 3))
    await RisingEdge(dut.clk)
    po, poe = model.clock(we, re, addr, wdata, pin)
    await Timer(1, unit="ns")
    assert int(dut.pin_out.value) == po, f"pin_out rtl={int(dut.pin_out.value):x} model={po:x}"
    assert int(dut.pin_oe.value) == poe, f"pin_oe rtl={int(dut.pin_oe.value):x} model={poe:x}"


@cocotb.test()
async def lanex_vs_model_random(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    model = MODEL
    ran = 0
    for seed in range(SEEDS):
        rng = random.Random(SEED_BASE + seed)
        WRITTEN.clear()
        dut.rst_n.value = 0
        dut.we.value = dut.re.value = 0
        for _ in range(3):
            await RisingEdge(dut.clk)
        model.reset()
        dut.pin_in_raw.value = 0xFF
        dut.rst_n.value = 1
        await RisingEdge(dut.clk)
        model.clock(0, 0, 0, 0, 0xFF)          # the first clock after reset release
        await Timer(1, unit="ns")
        await tick(dut, model, 1, 0, 0x01, rng.choice([0, 1, 1, 2, 3, 5]))
        await tick(dut, model, 1, 0, 0x02, rng.getrandbits(7))
        await tick(dut, model, 1, 0, 0x03, rng.getrandbits(16))
        await tick(dut, model, 1, 0, 0x05, rng.getrandbits(8))
        await tick(dut, model, 1, 0, 0x08, rng.getrandbits(10))
        await tick(dut, model, 1, 0, 0x09, rng.getrandbits(10))
        for i in range(32):
            w = rand_word(rng)
            await tick(dut, model, 1, 0, 0x20 + i, w & 0xFFFFFFFF)
            await tick(dut, model, 1, 0, 0x40 + i, w >> 32)
        await tick(dut, model, 1, 0, 0x00, 0x10)
        pin = 0xFF
        for cyc in range(CYCLES):
            if rng.random() < 0.15:
                pin = (pin & ~(1 << rng.randrange(8))) | (rng.getrandbits(1) << rng.randrange(8))
                if rng.random() < 0.2:
                    pin ^= rng.getrandbits(8)
            we = re = 0
            addr, wdata, r = rng.getrandbits(7), rng.getrandbits(32), rng.random()
            if r < 0.02:
                we, addr, wdata = 1, 0x00, rng.choice([1, 1, 1, 2, 4, 8, 16, 9, 5, 0x1F])
            elif r < 0.10:
                we, addr = 1, 0x04
            elif r < 0.16:
                re, addr = 1, 0x04
            elif r < 0.17:
                we, addr = 1, rng.choice([0x01, 0x02, 0x03, 0x05, 0x08, 0x09])
                wdata = rng.getrandbits(10) if addr in (8, 9) else rng.getrandbits(8) if addr != 1 else rng.choice([1, 2, 3])
            elif r < 0.19:
                i = rng.getrandbits(5)
                w = rand_word(rng)
                we, addr, wdata = 1, 0x20 + i + (0x20 if rng.random() < 0.5 else 0), (w & 0xFFFFFFFF)
            elif r < 0.30:
                re = 1
            else:
                addr = rng.choice([0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09]) | (rng.random() < 0.2) * 0x20
            await tick(dut, model, we, re, addr, wdata, pin)
            ran += model.running
    dut._log.info(f"lanex random compare passed: {SEEDS} programs x {CYCLES} clocks ({ran} running-cycles)")
    assert ran > SEEDS * 100


@cocotb.test()
async def lanex_timer_saturates_and_captures(dut):
    """Directed: the free-running timer must saturate at 0xFFFF (not wrap) and CAPTURE must latch + restart it."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    model = MODEL
    dut.rst_n.value = 0
    dut.we.value = dut.re.value = 0
    dut.pin_in_raw.value = 0xFF
    for _ in range(3):
        await RisingEdge(dut.clk)
    model.reset()
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    model.clock(0, 0, 0, 0, 0xFF)
    await Timer(1, unit="ns")
    for _ in range(70000):                                   # long enough to pass 0xFFFF
        await tick(dut, model, 0, 0, 0x07, 0)
    assert int(dut.rdata.value) == 0xFFFF == model.read(0x07), "timer must saturate at 0xFFFF"
    # one-step program: CAPTURE then halt
    await tick(dut, model, 1, 0, 0x20, 31 << 22)             # low word: COND = 31 (HALT)
    await tick(dut, model, 1, 0, 0x40, 0x8000)               # high word: CAPTURE (bit 47)
    await tick(dut, model, 1, 0, 0x00, 1)                    # start
    for _ in range(6):
        await tick(dut, model, 0, 0, 0x06, 0)
    assert int(dut.rdata.value) == model.read(0x06) and model.read(0x06) >= 0xFFFF - 4, "capture must latch the saturated timer"
    for _ in range(3):
        await tick(dut, model, 0, 0, 0x07, 0)
    assert int(dut.rdata.value) == model.read(0x07) and model.read(0x07) < 16, "capture must restart the timer"
