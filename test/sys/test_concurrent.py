"""All three required protocols running AT THE SAME TIME on three lanes, with
the I2C lane re-routed to other pads through the software crossbar."""
import random

import cocotb

import programs as P
from chiplib import *
from protocol_models import I2cSlave, SpiSlave, UartMonitor
from test_i2c import Bus, run


@cocotb.test()
async def uart_spi_i2c_concurrently_with_crossbar_remap(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(99)
    # crossbar: lane2.p0/p1 -> uio[2]/uio[3] (SDA/SCL), freeing nothing else
    await c.write(0x0C0, 0x8765A921)
    assert await c.read(0x0C0) == 0x8765A921

    # --- UART TX on lane0 (uio0)
    uart_data = [rng.getrandbits(8) for _ in range(4)]
    await c.load(0, P.uart_tx(100, 8, "even", 1))
    umon = UartMonitor(100, 8, "even", 1)
    for b in uart_data:
        await c.push(0, b)
    # --- SPI mode 3 on lane1 (uio4..7)
    spi_tx = [rng.getrandbits(8) for _ in range(4)]
    spi_rx = [rng.getrandbits(8) for _ in range(4)]
    await c.load(1, P.spi_master(3, 9))
    sslave = SpiSlave(3, spi_rx)
    for b in spi_tx:
        await c.push(1, b)
    # --- I2C slave on the REMAPPED pads
    islave = I2cSlave(0x48, read_data=[0xBE, 0xEF])
    bus = Bus(c, islave, sda_i=2, scl_i=3)

    def obs(ch):
        umon.feed(ch.uio(0))
        ch.ext_drive(6, sslave.feed(ch.uio(4), ch.uio(5), ch.uio(7)))

    c.observers.append(obs)
    await c.start_lane(0)
    await c.start_lane(1)
    # I2C transaction runs on lane2 while the other two are busy
    await run(c, P.i2c_start(30), chain=False, lane=2)
    await run(c, P.i2c_write_bytes(30), [0x48 << 1, 0x10, 0x20], lane=2)
    await run(c, P.i2c_start(30, repeated=True), lane=2)
    await run(c, P.i2c_write_bytes(30), [(0x48 << 1) | 1], lane=2)
    _, st, rx = await run(c, P.i2c_read_bytes(30), [0, 0], lane=2)
    await run(c, P.i2c_stop(30), lane=2)
    st0 = await c.wait_done(0, gap=40)
    st1 = await c.wait_done(1, gap=40)
    await c.idle(300)
    spi_got = [await c.pop(1) for _ in range(status_rxcount(st1))]
    assert [f["byte"] for f in umon.frames] == uart_data and not umon.timing_errors
    assert all(f["parity_ok"] and f["stop_ok"] for f in umon.frames)
    assert sslave.rx_bytes == spi_tx and spi_got == spi_rx and not sslave.violations
    assert islave.txns[0]["data"] == [0x10, 0x20] and rx == [0xBE, 0xEF]
    dut._log.info("UART 8E1 + SPI mode3 + I2C(write/repeated-START/read) all concurrent, I2C remapped to uio[2:3]: all OK")
