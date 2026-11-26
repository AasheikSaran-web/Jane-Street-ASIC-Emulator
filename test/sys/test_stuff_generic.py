"""The stuffing filter is a generic stage, not a CAN feature: HDLC-style (drop a 0 after five 1s,
NRZ) and USB-style (drop a 0 after six 1s, NRZI) streams through the same registers, plus a
violation on a stream that breaks the rule."""
import random

import cocotb

from chiplib import *

LRX = 0x300


def stuff_ones(bits, n):
    out, run = [], 0
    for b in bits:
        out.append(b)
        run = run + 1 if b else 0
        if run == n:
            out.append(0)
            run = 0
    return out


def nrzi(bits, start=1):
    lv, out = start, []
    for b in bits:
        if not b:
            lv ^= 1
        out.append(lv)
    return out


async def run(c, levels, nbits_expect, code, period, n):
    await c.write(LRX + 1, code | period << 8)
    await c.write(LRX + 5, 0b0000)
    await c.write(LRX + 2, 1)
    await c.write(LRX + 6, n | 1 << 4)                      # ones only
    await c.write(LRX + 0, 1 | 4 | 8)
    it = iter(levels)
    c.observers.append(lambda ch: ch.ext_drive(1, next(it, 1)))
    got = []
    t_end = c.cycle + len(levels) + 100
    while c.cycle < t_end:
        st = await c.read(LRX + 0)
        if (st >> 8) & 0xF:
            got.append(await c.read(LRX + 3))
    c.observers.clear()
    c.ext_drive(1, None)
    nb = await c.read(LRX + 4)
    st = await c.read(LRX + 0)
    while (await c.read(LRX + 0)) >> 8 & 0xF:
        got.append(await c.read(LRX + 3))
    await c.write(LRX + 0, 2 | 4 | 8)
    return got, nb, st


@cocotb.test()
async def stuffing_is_generic(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(5)
    for name, n, code in (("HDLC-style N=5 NRZ", 5, 0), ("USB-style N=6 NRZI", 6, 1)):
        for trial in range(6):
            payload = [0] + [1 if rng.random() < 0.8 else 0 for _ in range(rng.randint(30, 60))]   # long runs of ones
            st = stuff_ones(payload, n) + [0] * 12                 # trailing zeros keep the rule satisfied
            lv = nrzi(st) if code else st
            P = 40
            levels = [1] * 200 + [x for x in lv for _ in range(P)] + [lv[-1]] * 40
            got, nb, status = await run(c, levels, len(payload), code, P, n)
            bits = [(g >> i) & 1 for g in got for i in range(8)][:len(payload)]
            assert not (status >> 5) & 1, (name, "unexpected violation")
            assert bits == payload and len(bits) == len(payload), (name, trial, nb, len(bits))
    # a stream that breaks the rule: six ones in a row with no stuffed 0
    bad = [0] + [1] * 8 + [0, 1, 0]
    got, nb, status = await run(c, [1] * 200 + [x for x in bad for _ in range(40)] + [1] * 400, 3, 0, 40, 5)
    assert (status >> 5) & 1, "violation must be flagged"
    dut._log.info("stuffing filter: HDLC-style (N=5, NRZ) and USB-style (N=6, NRZI) streams destuffed exactly, rule violation flagged")
