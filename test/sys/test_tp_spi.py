"""SPI against the third-party cocotbext-spi models (Spencer Chang, MIT)."""
import random

import cocotb
from cocotb.triggers import Timer
from cocotbext.spi import SpiBus, SpiConfig, SpiMaster
from cocotbext.spi.devices.generic import SpiSlaveLoopback

import programs as P
from chiplib import *

LANE = 1       # lane1 as master: SCK uio4, MOSI uio5, MISO uio6, CS uio7


@cocotb.test()
async def chip_master_to_third_party_slave(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(21)
    for mode in range(4):
        cpol, cpha = mode >> 1, mode & 1
        for hd in (40, 12):
            bus = SpiBus(dut, sclk_name="p4", mosi_name="p5", miso_name="d6", cs_name="p7")
            cfg = SpiConfig(word_width=8, cpol=bool(cpol), cpha=bool(cpha), cs_active_low=True, sclk_freq=1e6)
            slave = SpiSlaveLoopback(bus, cfg)       # returns the word of the previous transaction
            sent = [rng.getrandbits(8) for _ in range(4)]
            got = []
            await c.load(LANE, P.spi_master(mode, hd))
            for b in sent:
                await c.push(LANE, b)
                await c.start_lane(LANE)
                st = await c.wait_done(LANE)
                got.append(await c.pop(LANE))
                await c.idle(40)
                await c.load(LANE, P.spi_master(mode, hd))
            # the loopback slave answers each transaction with the byte sent in the previous one
            assert got == [0] + sent[:-1], f"mode{mode} hd={hd}: chip read {got}, want {[0] + sent[:-1]}"
            assert await slave.get_contents() == sent[-1], "third-party slave did not capture the last chip byte"
            slave._run_coroutine_obj.cancel()
        dut._log.info(f"chip SPI master mode {mode} (hd 40 and 12) vs third-party SpiSlaveLoopback: MOSI and MISO correct")


@cocotb.test()
async def third_party_master_to_chip_slave(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(22)
    for mode in range(4):
        cpol, cpha = mode >> 1, mode & 1
        bus = SpiBus(dut, sclk_name="d4", mosi_name="d6", miso_name="p5", cs_name="d7")
        cfg = SpiConfig(word_width=8, cpol=bool(cpol), cpha=bool(cpha), sclk_freq=1e6, cs_active_low=True,
                        frame_spacing_ns=400)
        master = SpiMaster(bus, cfg)
        mtx = [rng.getrandbits(8) for _ in range(3)]
        stx = [rng.getrandbits(8) for _ in range(3)]
        await c.load(1, P.spi_slave(mode))
        for b in stx:
            await c.push(1, b)
        await c.start_lane(1)
        await master.write(mtx, burst=True)
        await master.wait()
        miso = list(master.read_nowait())
        await c.idle(300)
        st = await c.status(1)
        rx = [await c.pop(1) for _ in range(status_rxcount(st))]
        assert rx == mtx, f"mode{mode}: chip slave received {rx}, third-party master sent {mtx}"
        assert miso == stx, f"mode{mode}: third-party master read {miso}, chip slave sent {stx}"
        await c.lane_write(1, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        master._run_coroutine_obj.cancel()
        dut._log.info(f"chip SPI slave mode {mode} vs third-party SpiMaster: MOSI and MISO correct")
