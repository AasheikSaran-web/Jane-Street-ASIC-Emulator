import random

import cocotb

import programs as P
from chiplib import *
from protocol_models import SpiSlave

LANE = 1       # lane1: p0 SCK uio4, p1 MOSI uio5, p2 MISO uio6, p3 CS uio7


async def spi_xfer(c, mode, hd, tx, slave_tx):
    prog = await c.load(LANE, P.spi_master(mode, hd))
    slave = SpiSlave(mode, slave_tx)

    def obs(ch):
        miso = slave.feed(ch.uio(4), ch.uio(5), ch.uio(7))
        ch.ext_drive(6, miso)

    c.observers.append(obs)
    for b in tx:
        await c.push(LANE, b)
    await c.start_lane(LANE)
    st = await c.wait_done(LANE)
    await c.idle(20)
    c.observers.remove(obs)
    c.ext_drive(6, None)
    rx = [await c.pop(LANE) for _ in range(status_rxcount(st))]
    return slave, rx, st, prog


@cocotb.test()
async def spi_all_modes_and_speeds(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(7)
    for mode in range(4):
        for hd in (50, 12, 6, 5):
            n = rng.randint(1, 4)
            tx = [rng.getrandbits(8) for _ in range(n)]
            stx = [rng.getrandbits(8) for _ in range(n)]
            slave, rx, st, prog = await spi_xfer(c, mode, hd, tx, stx)
            assert slave.rx_bytes == tx, f"mode{mode} hd={hd} MOSI: {slave.rx_bytes} != {tx}"
            assert rx == stx, f"mode{mode} hd={hd} MISO: {rx} != {stx}"
            assert not slave.violations, slave.violations
            assert slave.cs_frames == 1, "CS must stay low across all queued bytes"
            per = slave.sck_periods()
            inside = [p for i, p in enumerate(per) if (i + 1) % 8 != 0]   # skip inter-byte gaps
            assert all(p == 2 * hd for p in inside), f"SCK period {set(inside)} != {2 * hd}"
            assert status_pc(st) == prog.labels["end"]
            assert (int(dut.uio_out.value) >> 4 & 1) == (mode >> 1 & 1), "SCK must idle at CPOL"
        dut._log.info(f"SPI mode {mode}: 1-4 byte full-duplex, hd=50/12/6/5, exact SCK period, CS held OK")


@cocotb.test()
async def spi_speed_limit_report(dut):
    """Characterise the max reliable SCK for a synchronous-slave latency model
    (this is a property of the 2-flop input synchroniser + slave delay)."""
    c = Chip(dut)
    await c.start()
    rng = random.Random(8)
    ok = {}
    for hd in (4, 3, 2):
        good = 0
        for mode in range(4):
            tx = [rng.getrandbits(8) for _ in range(2)]
            stx = [rng.getrandbits(8) for _ in range(2)]
            slave, rx, st, prog = await spi_xfer(c, mode, hd, tx, stx)
            good += (rx == stx and slave.rx_bytes == tx)
        ok[hd] = good
    dut._log.info(f"SPI max-speed probe (half period in clocks -> modes OK of 4): {ok}  "
                  f"[60 MHz clk: hd=5 -> 6 MHz SCK]")
