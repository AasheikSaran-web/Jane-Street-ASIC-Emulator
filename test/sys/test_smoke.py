import cocotb
from chiplib import *


@cocotb.test()
async def host_interface_and_crossbar(dut):
    c = Chip(dut)
    await c.start()
    assert await c.read(0x0C2) == 0x50454D31, "ID register"
    await c.write(0x0C3, 0xDEADBEEF)
    assert await c.read(0x0C3) == 0xDEADBEEF
    assert await c.read(0x0C0) == 0x87654321, hex(await c.read(0x0C0))
    # lane CSR / imem readback on all three lanes
    for lane in range(3):
        await c.lane_write(lane, R_DIV, 0x1234 + lane)
        assert await c.lane_read(lane, R_DIV) == 0x1234 + lane
        for i in range(16):
            await c.lane_write(lane, 0x10 + i, 0xA5000000 | (lane << 8) | i)
        for i in range(16):
            assert await c.lane_read(lane, 0x10 + i) == 0xA5000000 | (lane << 8) | i
    dut._log.info("host nibble interface, register map, 3 lanes OK")
