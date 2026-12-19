"""Benchmark of every protocol the chip has a program and an independent reference for.

Same method as test_bench.py (golden-reference loopback, CRC32 compare, suite ->
test case -> unit test, speed x message-length sweep): a reference model on the
other end of the pins is the Validator, the chip is the DUT.  A unit test passes
when the data the reference decoded (or returned) has the same CRC32 as the data
that was sent, and the reference saw no protocol violation.

For every protocol the report gives the fastest setting at which all unit tests
pass ("max speed").  Written to bench_all.md (directory BENCH_OUT or cwd).
"""
import os
import random
import zlib

import cocotb

import programs as P
import protocols as PR
from chiplib import *
from protocol_models import I2cSlave, UsbLsDecoder, ManchesterDecoder
import test_spi
import test_i2c
import test_can
import test_extra
import test_bench

CLK = 60e6
ROWS = []          # dict(proto, variant, param, n, ok, cycles, note)


def crc(b):
    return zlib.crc32(bytes(b)) & 0xFFFFFFFF


def add(proto, variant, param, n, ok, cycles, note=""):
    ROWS.append(dict(proto=proto, variant=variant, param=param, n=n, ok=bool(ok), cycles=cycles, note=note))
    with open(os.path.join(os.environ.get("BENCH_OUT", os.getcwd()), "bench_rows.jsonl"), "a") as f:
        f.write(repr(ROWS[-1]) + "\n")


# ------------------------------------------------------------------------ UART
@cocotb.test()
async def bench_uart(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(11)
    for div in (520, 130, 64, 32, 20, 16):
        for n in (1, 4, 16, 32):
            data = [rng.getrandbits(8) for _ in range(n)]
            try:
                r = await test_bench.echo_unit(dut, c, div, data)
                add("UART", "echo 8N1", div, n, r["ok"], r["cycles"])
            except Exception as e:
                add("UART", "echo 8N1", div, n, False, 0, type(e).__name__)


# ------------------------------------------------------------------------- SPI
@cocotb.test()
async def bench_spi(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(12)
    for mode in range(4):
        for hd in (50, 12, 8, 6, 5, 4, 3, 2):
            for n in (1, 2, 3, 4):
                tx = [rng.getrandbits(8) for _ in range(n)]
                stx = [rng.getrandbits(8) for _ in range(n)]
                t0 = c.cycle
                try:
                    slave, rx, st, prog = await test_spi.spi_xfer(c, mode, hd, tx, stx)
                    ok = crc(slave.rx_bytes) == crc(tx) and crc(rx) == crc(stx) and not slave.violations
                    add("SPI master", "mode %d" % mode, hd, n, ok, c.cycle - t0)
                except Exception as e:
                    add("SPI master", "mode %d" % mode, hd, n, False, 0, type(e).__name__)
                await c.lane_write(test_spi.LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)


# ------------------------------------------------------------------------- I2C
@cocotb.test()
async def bench_i2c(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(13)
    for div in (150, 40, 16, 8, 6, 4):
        for n in (1, 2, 3):
            for rw in ("write", "read"):
                wdata = [rng.getrandbits(8) for _ in range(n)]
                rdata = [rng.getrandbits(8) for _ in range(n)]
                slave = I2cSlave(0x50, read_data=rdata)
                bus = test_i2c.Bus(c, slave)
                t0 = c.cycle
                ok = False
                try:
                    await test_i2c.first(c, P.i2c_start(div))
                    if rw == "write":
                        await test_i2c.run(c, P.i2c_write_bytes(div), [0x50 << 1] + wdata)
                    else:
                        await test_i2c.run(c, P.i2c_write_bytes(div), [(0x50 << 1) | 1])
                        _, _, rx = await test_i2c.run(c, P.i2c_read_bytes(div), [0] * n)
                    await test_i2c.run(c, P.i2c_stop(div))
                    await c.idle(60)
                    t = slave.txns
                    if rw == "write":
                        ok = bool(t) and t[0]["rw"] == 0 and crc(t[0]["data"]) == crc(wdata) and not t[0]["nack"]
                    else:
                        ok = bool(t) and t[0]["rw"] == 1 and crc(rx) == crc(rdata)
                except Exception as e:
                    add("I2C master", rw, div, n, False, 0, type(e).__name__)
                    bus.detach()
                    continue
                bus.detach()
                add("I2C master", rw, div, n, ok, c.cycle - t0)


# ------------------------------------------------------------------------- CAN
@cocotb.test()
async def bench_can(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(14)
    for bc in (240, 120, 60, 30, 20, 16):
        test_can.N = bc
        for dlc in (0, 1, 4, 8):
            ident = rng.getrandbits(11)
            data = [rng.getrandbits(8) for _ in range(dlc)]
            t0 = c.cycle
            try:
                dec, node, st, rx, left, stuffed, pad = await test_can.can_send(c, ident, data)
                f = dec.frames[0] if dec.frames else None
                ok = (f is not None and not dec.errors and f["id"] == ident and crc(f["data"]) == crc(data)
                      and f["crc_ok"] and f["acked"])
                add("CAN TX", "std 11-bit", bc, dlc, ok, c.cycle - t0)
            except Exception as e:
                add("CAN TX", "std 11-bit", bc, dlc, False, 0, type(e).__name__)
            await c.lane_write(0, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    test_can.N = 60



async def usb_blind(c, raw, bit):
    """Push-only pacing: a status poll costs 16 clocks, so polling caps the lane at 4 clocks/bit."""
    levels = PR.usb_nrzi(PR.usb_stuff(raw))
    levels = [0] * ((-len(levels)) % 8) + levels
    full, r, _ = PR.pack_lsb(levels)
    await c.load(0, P.usb_ls_packet(bit))
    dec = UsbLsDecoder(bit)
    c.observers.append(lambda ch: dec.feed(ch.uio(0), ch.uio(1)))
    rest = list(full)
    for b in rest[:4]:
        await c.push(0, b)
    rest = rest[4:]
    await c.start_lane(0)
    while rest:
        await c.push(0, rest.pop(0))
        await c.idle(max(8 * bit - 15, 0))
    await c.wait_done(0, gap=30)
    await c.idle(3 * bit + 30)
    c.observers.clear()
    return dec


# ------------------------------------------------------------------- USB / ETH
@cocotb.test()
async def bench_usb_eth(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(15)
    await test_extra.load_table(c, 0xA001)
    for bit in (40, 12, 6, 4, 3, 2):
        for n in (0, 4, 8):
            payload = [rng.getrandbits(8) for _ in range(n)]
            t0 = c.cycle
            try:
                crc16 = (await test_extra.hw_crc(c, payload, 0xFFFF)) ^ 0xFFFF
                raw = PR.bits_lsb([0x80, PR.usb_pid_byte(0x3)] + payload + [crc16 & 0xFF, crc16 >> 8])
                dec = await usb_blind(c, raw, bit)
                by = dec.packets[0]["bytes"] if dec.packets else []
                ok = (not dec.errors) and crc(by[2:2 + n]) == crc(payload) and len(by) == n + 4
                add("USB low-speed TX", "DATA0 + CRC16", bit, n, ok, c.cycle - t0)
            except Exception as e:
                add("USB low-speed TX", "DATA0 + CRC16", bit, n, False, 0, type(e).__name__)
            await c.lane_write(0, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)


@cocotb.test()
async def bench_eth(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(16)
    await test_extra.load_table(c, 0xEDB88320)
    dst, src = [0x02, 0x11, 0x22, 0x33, 0x44, 0x55], [0x02, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE]
    for H in (6, 4, 3, 2):
        for plen in (46,):
            payload = [rng.getrandbits(8) for _ in range(plen)]
            body = dst + src + [0x08, 0x00] + payload
            t0 = c.cycle
            try:
                fcs = (await test_extra.hw_crc(c, body, 0xFFFFFFFF)) ^ 0xFFFFFFFF
                frame = [0x55] * 7 + [0xD5] + body + [fcs & 0xFF, fcs >> 8 & 0xFF, fcs >> 16 & 0xFF, fcs >> 24 & 0xFF]
                lane_bytes, r, _ = PR.pack_lsb(PR.manchester_halfbits(frame))
                await c.load(0, P.manchester_tx(H))
                dec = ManchesterDecoder(H)
                obs = lambda ch: dec.feed(ch.uio(0))
                c.observers.append(obs)
                for b in lane_bytes[:4]:
                    await c.push(0, b)
                rest = lane_bytes[4:]
                await c.start_lane(0)
                while rest:
                    await c.push(0, rest.pop(0))
                    await c.idle(max(8 * H - 15, 0))
                await c.wait_done(0, gap=10)
                await c.idle(60)
                c.observers.remove(obs)
                got = dec.frames[0]["bytes"] if dec.frames else []
                ok = (not dec.errors) and crc(got) == crc(frame)
                add("10BASE-T TX", "Manchester + FCS", H, plen, ok, c.cycle - t0)
            except Exception as e:
                add("10BASE-T TX", "Manchester + FCS", H, plen, False, 0, type(e).__name__)
            c.observers.clear()
            await c.lane_write(0, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)


# ---------------------------------------------------------------------- report
RATE = {  # protocol -> (param meaning, function param -> rate in Hz at CLK)
    "UART": ("clocks/bit", lambda p: CLK / p, "baud"),
    "SPI master": ("half-period clocks", lambda p: CLK / (2 * p), "SCK Hz"),
    "I2C master": ("div (SCL = clk/4div)", lambda p: CLK / (4 * p), "SCL Hz"),
    "CAN TX": ("clocks/bit", lambda p: CLK / p, "bit/s"),
    "USB low-speed TX": ("clocks/bit", lambda p: CLK / p, "bit/s"),
    "10BASE-T TX": ("clocks/half-bit", lambda p: CLK / (2 * p), "bit/s"),
}


def fmt(hz):
    return "%.2f Mb/s" % (hz / 1e6) if hz >= 1e6 else "%.1f kb/s" % (hz / 1e3)


@cocotb.test()
async def zz_report(dut):
    lines = ["# Protocol benchmark (loopback against independent reference models)", "",
             "Clock assumed: 60 MHz. A unit test passes when the CRC32 of the data the reference",
             "decoded equals the CRC32 of the data sent and the reference saw no violation.", "",
             "| protocol | variant | unit tests | passed | fastest setting where ALL pass | rate at 60 MHz | slowest failing |",
             "|---|---|---|---|---|---|---|"]
    keys = []
    for r in ROWS:
        k = (r["proto"], r["variant"])
        if k not in keys:
            keys.append(k)
    for proto, variant in keys:
        rs = [r for r in ROWS if r["proto"] == proto and r["variant"] == variant]
        params = sorted({r["param"] for r in rs}, reverse=True)       # slow -> fast
        allpass = [p for p in params if all(r["ok"] for r in rs if r["param"] == p)]
        failing = [p for p in params if not all(r["ok"] for r in rs if r["param"] == p)]
        fast = min(allpass) if allpass else None
        # fastest setting such that it and every slower one pass
        ok_run = None
        for p in params:
            if p in allpass:
                ok_run = p
            else:
                break
        meaning, fn, unit = RATE[proto]
        rate = fmt(fn(ok_run)) + " " + unit if ok_run else "-"
        lines.append("| %s | %s | %d | %d | %s | %s | %s |" % (
            proto, variant, len(rs), sum(r["ok"] for r in rs),
            ("%s = %s" % (meaning, ok_run)) if ok_run else "none",
            rate, ("%s" % failing[0] if failing and ok_run != failing[0] else "-") if failing else "-"))
    lines += ["", "## Every unit test", "",
              "| protocol | variant | setting | length | CRC match | cycles | note |", "|---|---|---|---|---|---|---|"]
    for r in ROWS:
        lines.append("| %s | %s | %s | %d | %s | %d | %s |" % (
            r["proto"], r["variant"], r["param"], r["n"], "yes" if r["ok"] else "NO", r["cycles"], r["note"]))
    md = "\n".join(lines) + "\n"
    out = os.path.join(os.environ.get("BENCH_OUT", os.getcwd()), "bench_all.md")
    with open(out, "w") as f:
        f.write(md)
    dut._log.info("\n" + "\n".join(lines[:16]))
