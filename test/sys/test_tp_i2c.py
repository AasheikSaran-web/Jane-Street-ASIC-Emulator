"""I2C against the third-party cocotbext-i2c models (Alex Forencich, MIT)."""
import cocotb
from cocotbext.i2c import I2cMaster, I2cMemory

import programs as P
import programs_x as X
from chiplib import *
from test_wide import setup

LANE = 0          # SDA uio0, SCL uio1


async def run(c, prog_text, push=(), chain=True):
    await c.load(LANE, prog_text, chain=chain)
    for b in push:
        await c.push(LANE, b)
    await c.start_lane(LANE)
    st = await c.wait_done(LANE, gap=15)
    return st, [await c.pop(LANE) for _ in range(status_rxcount(st))]


@cocotb.test()
async def chip_master_to_third_party_memory(dut):
    c = Chip(dut)
    await c.start()
    mem = I2cMemory(sda=dut.p0, sda_o=dut.d0, scl=dut.p1, scl_o=dut.d1, addr=0x50, size=256)
    div = 8
    await run(c, P.i2c_start(div), chain=False)
    st, _ = await run(c, P.i2c_write_bytes(div), [0x50 << 1, 0x10, 0xDE])      # addr, pointer, first byte
    await run(c, P.i2c_write_bytes(div), [0xAD, 0xBE])
    await run(c, P.i2c_stop(div))
    await c.idle(100)
    assert mem.read_mem(0x10, 3) == bytes([0xDE, 0xAD, 0xBE]), mem.read_mem(0x10, 3).hex()
    # random-read: set pointer, repeated START, read three bytes
    await run(c, P.i2c_start(div))
    await run(c, P.i2c_write_bytes(div), [0x50 << 1, 0x10])
    await run(c, P.i2c_start(div, repeated=True))
    await run(c, P.i2c_write_bytes(div), [(0x50 << 1) | 1])
    st, rx = await run(c, P.i2c_read_bytes(div), [0, 0, 0])
    await run(c, P.i2c_stop(div))
    assert rx == [0xDE, 0xAD, 0xBE], f"read back {rx}"
    dut._log.info("chip I2C master vs third-party I2cMemory: page write, pointer set, repeated-START read OK")


@cocotb.test()
async def third_party_master_to_chip_target(dut):
    c = Chip(dut)
    await c.start()
    await setup(c)
    for speed in (100e3, 400e3):
        m = I2cMaster(sda=dut.p0, sda_o=dut.d0, scl=dut.p1, scl_o=dut.d1, speed=speed)
        # write role
        await c.load_x(X.i2c_target_write(0x50))
        await c.xwrite(R_CTRL, CTRL_START)
        await m.write(0x50, [0xDE, 0xAD, 0xBE])
        await m.send_stop()
        await c.idle(400)
        st = await c.xread(R_CTRL)
        got = [await c.xread(4) for _ in range(status_rxcount(st))]
        assert got == [0xDE, 0xAD, 0xBE], f"{speed}: target received {got}"
        await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        # read role
        await c.load_x(X.i2c_target_read(0x2A))
        for b in (0xC3, 0x5A, 0x81):
            await c.xwrite(4, b)
        await c.xwrite(R_CTRL, CTRL_START)
        data = await m.read(0x2A, 3)
        await m.send_stop()
        assert list(data) == [0xC3, 0x5A, 0x81], f"{speed}: controller read {list(data)}"
        await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        dut._log.info(f"third-party I2cMaster at {int(speed/1e3)} kHz vs chip target: write and read roles OK")
