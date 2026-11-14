import random

import cocotb
from cocotb.triggers import RisingEdge

import programs as P
from chiplib import *
from protocol_models import UartMonitor, uart_levels

LANE = 0           # lane0 p0 -> uio[0]


async def run_tx(c, div, nbits, parity, stop, data, preload=4):
    prog = P.uart_tx(div, nbits, parity, stop)
    lprog = await c.load(LANE, prog)
    mon = UartMonitor(div, nbits, parity, stop)
    c.observers.append(lambda ch: mon.feed(ch.uio(0)))
    mask = (1 << nbits) - 1
    for b in data[:preload]:
        await c.push(LANE, b & mask)
    await c.start_lane(LANE)
    rest = list(data[preload:])
    # stream the remaining bytes while the lane is transmitting
    while rest:
        st = await c.status(LANE)
        if status_txcount(st) < 3:
            await c.push(LANE, rest.pop(0) & mask)
    st = await c.wait_done(LANE)
    await c.idle(3 * div + 20)
    c.observers.clear()
    return mon, st, lprog


@cocotb.test()
async def uart_tx_formats(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(1)
    cases = [(521, 8, None, 1), (434, 8, None, 1), (52, 8, "even", 1), (16, 7, "odd", 2),
             (16, 8, "even", 2), (5, 8, None, 1), (2, 8, "odd", 1), (3, 5, None, 1)]
    for div, nbits, parity, stop in cases:
        n = 4 if (div >= 400 or div < 8) else 10   # div<8: frame shorter than a host push; FIFO(4) only
        data = [rng.getrandbits(nbits) for _ in range(n)]
        mon, st, lp = await run_tx(c, div, nbits, parity, stop, data)
        got = [f["byte"] for f in mon.frames]
        assert got == data, f"div={div} {nbits}{parity}{stop}: got {got} want {data}"
        assert all(f["start_ok"] and f["stop_ok"] and f["parity_ok"] for f in mon.frames)
        assert not mon.timing_errors, f"timing grid violations: {mon.timing_errors[:3]}"
        assert status_pc(st) == lp.labels["end"], f"pc={status_pc(st)}"
        total = 1 + nbits + (1 if parity else 0) + stop
        starts = [f["t0"] for f in mon.frames]
        for a, b in zip(starts, starts[1:]):
            assert b - a == total * div + 1, f"inter-frame spacing {b - a} != {total * div + 1}"
        dut._log.info(f"UART TX div={div} {nbits}{(parity or 'N')[0].upper()}{stop}: {n} frames OK "
                      f"(exact bit grid, back-to-back)")


async def run_rx(c, half_div, nbits, parity, levels, expect_n, continuous=True):
    div = 2 * half_div
    prog = P.uart_rx(half_div, nbits, parity, continuous)
    global LAST_RX
    LAST_RX = await c.load(LANE, prog)
    await c.start_lane(LANE)
    it = iter(levels)

    def drive(ch):
        v = next(it, None)
        ch.ext_drive(0, v if v is not None else None)

    c.observers.append(drive)
    await c.idle(len(levels) + 5)
    c.observers.remove(drive)
    c.ext_drive(0, None)
    st = await c.status(LANE)
    got = []
    for _ in range(status_rxcount(st)):
        got.append(await c.pop(LANE))
    return got, st


@cocotb.test()
async def uart_rx_formats_and_tolerance(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(2)
    for hd, nbits, parity, stop in [(260, 8, None, 1), (26, 8, "even", 1), (8, 8, "odd", 1), (3, 8, None, 2)]:
        div = 2 * hd
        for err in (0.0, +0.02, -0.02):
            data = [rng.getrandbits(8) for _ in range(4)]
            lv = uart_levels(data, div, nbits, parity, stop, gap_bits=1, err=err)
            got, st = await run_rx(c, hd, nbits, parity, lv, 4)
            assert got == data, f"RX div={div} {parity} err={err}: got {got} want {data} pc={status_pc(st)}"
            await c.lane_write(LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        dut._log.info(f"UART RX div={div} {nbits}{(parity or 'N')[0].upper()}{stop}: exact + 2% slow/fast OK")


@cocotb.test()
async def uart_rx_error_detection_and_tolerance_limit(dut):
    c = Chip(dut)
    await c.start()
    hd = 26
    div = 2 * hd
    # parity error -> halts at perr
    lv = uart_levels([0x55], div, 8, "even", 1)
    # corrupt parity bit: flip level during parity bit time
    k = lv.index(0)
    pbit = k + 9 * div
    for i in range(pbit, pbit + div):
        lv[i] ^= 1
    got, st = await run_rx(c, hd, 8, "even", lv, 0)
    assert status_pc(st) == LAST_RX.labels['perr'] and not (st & ST_BUSY), f"expected halt at perr, pc={status_pc(st)}"
    assert got == [], "byte with bad parity must not be pushed"
    await c.lane_write(LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    # framing error (stop bit low) -> halts at ferr
    lv = uart_levels([0xA3], div, 8, "even", 1)
    k = lv.index(0)
    sb = k + 10 * div
    for i in range(sb, sb + div):
        lv[i] = 0
    lv += [1] * (2 * div)
    got, st = await run_rx(c, hd, 8, "even", lv, 0)
    assert status_pc(st) == LAST_RX.labels['ferr'] and got == [], f"framing error: pc={status_pc(st)} got={got}"
    await c.lane_write(LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    # beyond tolerance (+-6%) the receiver must NOT silently return correct data
    bad = 0
    for err in (0.06, -0.06):
        lv = uart_levels([0x5A, 0xC3, 0x81, 0x3C], div, 8, "even", 1, gap_bits=1, err=err)
        got, st = await run_rx(c, hd, 8, "even", lv, 0)
        bad += (got != [0x5A, 0xC3, 0x81, 0x3C])
        await c.lane_write(LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    assert bad >= 1, "6% baud error should break reception (tolerance limit)"
    dut._log.info("UART RX: parity error / framing error detected; 6% baud error breaks RX as expected")
