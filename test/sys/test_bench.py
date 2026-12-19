"""Loopback benchmark / profile of the chip (UART echo suite).

Method (after the hardware-in-the-loop framework of R. Rossino, Politecnico di
Torino 2025): a golden reference (the Python line models) is the Validator, the
chip is the DUT.  Per unit test the Validator sends N random bytes, the DUT
receives them and echoes them back, and the Validator compares the CRC32 of
what it sent with the CRC32 of what it decoded from the echo.

  suite      : UART echo, every parameter combination
  test case  : a fixed bit time (clocks per bit)
  unit test  : one message length, 1 .. 32 bytes

Per unit test it also records what the NTNU bit-banging study (Solvang 2016)
compares: how long the engines are busy for the transfer, and how many host bus
operations it needed.  Results are printed as a table and written to
bench_uart.md in the working directory.
"""
import os
import random
import zlib

import cocotb
from cocotb.triggers import RisingEdge

import programs as P
from chiplib import *
from protocol_models import UartMonitor, uart_levels

RX_LANE, TX_LANE = 0, 1          # RX on lane0 p0 (uio[0]), echo on lane1 p0 (uio[4])
GAP_BITS = 2                      # idle bits the Validator leaves between frames
LENGTHS = [1, 2, 3, 4, 8, 16, 32]
# clocks per bit (even); at 60 MHz: 520 ~ 115 kbaud, 130 ~ 461k, 64 ~ 937k
DIVS = [520, 130, 64, 32, 20, 16]
MUST_PASS = {520, 130, 64}        # configurations the chip is specified to handle
CLK_HZ = 60e6

ROWS = []


def active_probe(dut):
    """Signals that say whether an engine is running (None if not reachable)."""
    probes = []
    for i in (RX_LANE, TX_LANE):
        try:
            probes.append(dut.dut.g_lane[i].u_lane.running)
        except Exception:
            probes.append(None)
    return probes


async def echo_unit(dut, c, div, data):
    n = len(data)
    await c.load(RX_LANE, P.uart_rx(div // 2, 8, None, True))
    await c.load(TX_LANE, P.uart_tx(div, 8, None, 1))
    lv = uart_levels(data, div, 8, None, 1, gap_bits=GAP_BITS, idle_bits=2)
    mon = UartMonitor(div, 8, None, 1)
    probes = active_probe(dut)
    act = [0, 0]
    ops = {"n": 0}
    orig_w, orig_r = c.write, c.read

    async def w(a, d):
        ops["n"] += 1
        return await orig_w(a, d)

    async def r(a):
        ops["n"] += 1
        return await orig_r(a)

    c.write, c.read = w, r
    it = iter(lv)

    def drive(ch):
        v = next(it, None)
        ch.ext_drive(0, v)
        mon.feed(ch.uio(4))
        for k in (0, 1):
            if probes[k] is not None and int(probes[k].value):
                act[k] += 1

    c.observers.append(drive)
    t0 = c.cycle
    await c.start_lane(RX_LANE)
    limit = t0 + len(lv) + 60 * div
    popped = 0
    while c.cycle < limit and len(mon.frames) < n:
        st = await c.status(RX_LANE)
        for _ in range(status_rxcount(st)):
            b = await c.pop(RX_LANE)
            await c.push(TX_LANE, b)
            popped += 1
        st1 = await c.status(TX_LANE)
        if not (st1 & ST_BUSY) and status_txcount(st1) > 0:
            await c.lane_write(TX_LANE, R_CTRL, CTRL_CLEAR | CTRL_START)
    await c.idle(2 * div)
    cycles = c.cycle - t0
    c.observers.remove(drive)
    c.write, c.read = orig_w, orig_r
    c.ext_drive(0, None)
    await c.lane_write(RX_LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    await c.lane_write(TX_LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    echoed = bytes(f["byte"] for f in mon.frames)
    ok = (zlib.crc32(echoed) == zlib.crc32(bytes(data))) and echoed == bytes(data)
    return dict(div=div, n=n, ok=ok, cycles=cycles, act_rx=act[0], act_tx=act[1],
                host_ops=ops["n"], timing_errors=len(mon.timing_errors), got=len(echoed))


def table():
    out = ["| clocks/bit | baud @60 MHz | bytes | CRC match | cycles | us/byte | goodput kB/s | RX engine busy | TX engine busy | host bus ops |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for r in ROWS:
        us = r["cycles"] / CLK_HZ * 1e6 / r["n"]
        gp = r["n"] / (r["cycles"] / CLK_HZ) / 1e3
        busy = lambda a: "%.1f %%" % (100.0 * a / r["cycles"]) if r["cycles"] else "-"
        out.append("| %d | %d | %d | %s | %d | %.1f | %.2f | %s | %s | %d |" % (
            r["div"], round(CLK_HZ / r["div"]), r["n"], "yes" if r["ok"] else "NO (%d/%d frames)" % (r["got"], r["n"]),
            r["cycles"], us, gp, busy(r["act_rx"]), busy(r["act_tx"]), r["host_ops"]))
    return "\n".join(out)


@cocotb.test()
async def uart_echo_loopback_suite(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(2025)
    failures = []
    for div in DIVS:
        for n in LENGTHS:
            data = [rng.getrandbits(8) for _ in range(n)]
            row = await echo_unit(dut, c, div, data)
            ROWS.append(row)
            if not row["ok"] and div in MUST_PASS:
                failures.append((div, n))
            dut._log.info("div=%d n=%d crc_match=%s cycles=%d" % (div, n, row["ok"], row["cycles"]))
    md = table()
    dut._log.info("\n" + md)
    with open(os.path.join(os.environ.get("BENCH_OUT", os.getcwd()), "bench_uart.md"), "w") as f:
        f.write(md + "\n")
    assert not failures, f"echo CRC mismatch in required configurations: {failures}"
