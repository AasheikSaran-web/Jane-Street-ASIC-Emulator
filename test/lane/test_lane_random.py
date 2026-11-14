"""Lane RTL vs golden model, cycle-for-cycle, on RANDOM microcode.

For each seed: reset both, load 16 random (constrained) step words, random
config, then run N clocks with random pin inputs, random FIFO traffic and
random control writes.  After every clock the registered pin outputs must
match; before every clock the combinational read-data must match.  Any
divergence in any step semantics (parity slot, open-drain data, tick/hold
counters, FIFO corner cases, flags...) is caught without writing a
per-protocol reference model.
"""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from lane_model import LaneModel

WRITTEN = set()
SEEDS = int(os.environ.get("LANE_SEEDS", 120))
SEED_BASE = int(os.environ.get("LANE_SEED_BASE", 0))
CYCLES = int(os.environ.get("LANE_CYCLES", 900))


def rand_word(rng):
    w = 0
    w |= rng.getrandbits(4) << 0                      # PIN_OUT
    w |= rng.getrandbits(4) << 4                      # PIN_OE
    w |= (rng.random() < 0.45) << 8                   # SHIFT_EN
    w |= rng.getrandbits(1) << 9                      # SHIFT_DIR
    w |= (rng.random() < 0.40) << 10                  # SAMPLE_EN
    hold = rng.random() < 0.6
    w |= hold << 11
    w |= (rng.random() < 0.25) << 12                  # ITER_LOAD
    w |= (rng.random() < 0.30) << 13                  # ITER_DEC
    w |= rng.choice([0, 1, 2, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14,
                     15, 12, 4, 8]) << 14             # COND
    w |= rng.getrandbits(4) << 18                     # ADDR
    w |= (rng.randint(0, 5) if hold else rng.getrandbits(8)) << 22   # IMM
    w |= (rng.random() < 0.30) << 30                  # TX_POP
    w |= (rng.random() < 0.30) << 31                  # RX_PUSH
    return w


async def tick(dut, model, we=0, re=0, addr=0, wdata=0, pin=0xF):
    dut.we.value = we
    dut.re.value = re
    dut.addr.value = addr
    dut.wdata.value = wdata
    dut.pin_in_raw.value = pin
    await Timer(1, unit="ns")
    exp_r = model.read(addr)
    rv = dut.rdata.value
    if not rv.is_resolvable:
        # imem has no reset (area): an never-written word legitimately reads X
        assert (addr >> 4) & 3 == 1 and (addr & 0xF) not in WRITTEN, (
            f"unexpected X on rdata addr={addr:#x}")
    else:
        got_r = int(rv)
        assert got_r == exp_r, (
            f"rdata mismatch addr={addr:#x}: rtl={got_r:#x} model={exp_r:#x}")
    if we and (addr >> 4) & 3 == 1:
        WRITTEN.add(addr & 0xF)
    await RisingEdge(dut.clk)
    po, poe = model.clock(we, re, addr, wdata, pin)
    await Timer(1, unit="ns")
    assert int(dut.pin_out.value) == po, f"pin_out rtl={int(dut.pin_out.value):x} model={po:x}"
    assert int(dut.pin_oe.value) == poe, f"pin_oe rtl={int(dut.pin_oe.value):x} model={poe:x}"


@cocotb.test()
async def lane_vs_model_random(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    total_steps_entered = 0
    model = LaneModel()   # imem persists across resets in RTL (no reset), so does the model's
    for seed in range(SEEDS):
        rng = random.Random(SEED_BASE + seed)
        WRITTEN.clear()
        dut.rst_n.value = 0
        dut.we.value = 0
        dut.re.value = 0
        for _ in range(3):
            await RisingEdge(dut.clk)
        model.reset()
        dut.pin_in_raw.value = 0xF
        dut.rst_n.value = 1
        await RisingEdge(dut.clk)
        model.clock(0, 0, 0, 0, 0xF)           # the first clock after reset release
        await Timer(1, unit="ns")

        # configuration
        await tick(dut, model, 1, 0, 0x01, rng.choice([0, 1, 1, 2, 3, 5]))
        await tick(dut, model, 1, 0, 0x02, rng.getrandbits(9))
        await tick(dut, model, 1, 0, 0x03, rng.getrandbits(8))
        for i in range(16):
            await tick(dut, model, 1, 0, 0x10 + i, rand_word(rng))
        await tick(dut, model, 1, 0, 0x00, 0x10)        # apply idle

        pin = 0xF
        for cyc in range(CYCLES):
            if rng.random() < 0.12:
                pin = (pin & ~(1 << rng.randrange(4))) | (rng.getrandbits(1) << rng.randrange(4))
                pin ^= rng.getrandbits(4) if rng.random() < 0.2 else 0
            we = re = 0
            addr = rng.getrandbits(6)
            wdata = rng.getrandbits(32)
            r = rng.random()
            if r < 0.02:                                  # control write
                we, addr = 1, 0x00
                wdata = rng.choice([1, 1, 1, 2, 4, 8, 16, 1 | 8, 5, 9, 0x1F])
            elif r < 0.10:                                # TX FIFO push
                we, addr = 1, 0x04
            elif r < 0.16:                                # RX FIFO pop
                re, addr = 1, 0x04
            elif r < 0.17:                                # reconfigure
                we, addr = 1, rng.choice([0x01, 0x02, 0x03])
                wdata = rng.getrandbits(9) if addr != 1 else rng.choice([1, 2, 3])
            elif r < 0.18:                                # imem write while idle/run
                we, addr = 1, 0x10 + rng.getrandbits(4)
                wdata = rand_word(rng)
            elif r < 0.30:                                # plain reads
                re = 1
            else:
                addr = rng.choice([0x00, 0x01, 0x02, 0x03, 0x04]) | (rng.random() < 0.2) * 0x10
            await tick(dut, model, we, re, addr, wdata, pin)
            total_steps_entered += model.running
    dut._log.info(f"random lane compare passed: {SEEDS} programs x {CYCLES} clocks "
                  f"({total_steps_entered} running-cycles exercised)")
    assert total_steps_entered > SEEDS * 100, "random programs barely ran"
