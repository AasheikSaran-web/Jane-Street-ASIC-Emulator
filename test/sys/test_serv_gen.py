"""The on-chip generator: SERV (RV32I firmware) expands a short descriptor into
a lane's microcode table.  Every generated word is compared with the Python
assembler's output for the same protocol (two independent implementations)."""
import cocotb

import programs as P
import uasm
from chiplib import *

MB = 0xC8


async def serv_run(c, cmd, lane, params, timeout=400):
    for i, v in enumerate(params):
        await c.write(MB + 1 + i, v)
    await c.write(MB + 0, cmd | (lane << 8))          # command word LAST
    for _ in range(timeout):
        if (await c.read(MB + 0)) == 0:
            break
        await c.idle(300)
    else:
        raise AssertionError(f"SERV did not finish cmd {cmd}")
    assert await c.read(MB + 7) == 1, "firmware reported an error"


async def check_lane(c, lane, prog, what):
    exp_cfg = dict(prog.config_writes())
    for reg in (1, 2, 3):
        got = await c.lane_read(lane, reg)
        want = exp_cfg[reg]
        assert got == want, f"{what}: CSR{reg} {got:#x} != {want:#x}"
    for i, w in enumerate(prog.words):
        got = await c.lane_read(lane, 0x10 + i)
        assert got == w, (f"{what}: step {i} generated {got:#010x} [{uasm.disassemble(got)}] "
                          f"expected {w:#010x} [{uasm.disassemble(w)}]")


CASES = [
    ("UART TX 115200 8N1", 1, [521, 8, 0, 1], lambda: P.uart_tx(521, 8, None, 1)),
    ("UART TX 8E1", 1, [52, 8, 1, 1], lambda: P.uart_tx(52, 8, "even", 1)),
    ("UART TX 7O2", 1, [16, 7, 2, 2], lambda: P.uart_tx(16, 7, "odd", 2)),
    ("UART RX 8N1", 2, [260, 8, 0, 1], lambda: P.uart_rx(260, 8, None, True)),
    ("UART RX 8E1", 2, [26, 8, 1, 1], lambda: P.uart_rx(26, 8, "even", True)),
    ("UART RX 8O1 single", 2, [8, 8, 2, 0], lambda: P.uart_rx(8, 8, "odd", False)),
    ("SPI mode0", 3, [0, 25], lambda: P.spi_master(0, 25)),
    ("SPI mode1", 3, [1, 6], lambda: P.spi_master(1, 6)),
    ("SPI mode2", 3, [2, 9], lambda: P.spi_master(2, 9)),
    ("SPI mode3", 3, [3, 4], lambda: P.spi_master(3, 4)),
    ("I2C start", 4, [150], lambda: P.i2c_start(150, False)),
    ("I2C repeated start", 5, [40], lambda: P.i2c_start(40, True)),
    ("I2C write", 6, [150], lambda: P.i2c_write_bytes(150)),
    ("I2C read", 7, [40], lambda: P.i2c_read_bytes(40)),
    ("I2C stop", 8, [40], lambda: P.i2c_stop(40)),
    ("USB-LS 1.5Mb/s", 9, [40], lambda: P.usb_ls_packet(40)),
    ("10BASE-T", 10, [3], lambda: P.manchester_tx(3)),
    ("PS/2", 11, [1200], lambda: P.ps2_tx(1200)),
    ("NoC link", 12, [], lambda: P.noc_link_tx()),
]


@cocotb.test()
async def serv_generates_every_protocol_table(dut):
    c = Chip(dut)
    await c.start()
    await c.write(0xC4, 1)                                 # release SERV from reset
    for lane, (name, cmd, params, ref) in enumerate(CASES):
        lane = lane % 3
        await serv_run(c, cmd, lane, params)
        await check_lane(c, lane, uasm.assemble(ref()), name)
        dut._log.info(f"SERV generated {name} -> lane {lane}: all {len(uasm.assemble(ref()))} steps + CSRs identical to the assembler")


@cocotb.test()
async def serv_generated_programs_run_real_protocols(dut):
    """End to end: descriptor -> SERV -> table -> lane -> pins -> independent decoder."""
    import random
    from protocol_models import UartMonitor, SpiSlave
    c = Chip(dut)
    await c.start()
    rng = random.Random(77)
    await c.write(0xC4, 1)
    # UART 8E1 @ 115200 generated on chip, transmitted by lane 0
    await serv_run(c, 1, 0, [521, 8, 1, 1])
    await c.lane_write(0, R_CTRL, CTRL_IDLE)
    mon = UartMonitor(521, 8, "even", 1)
    data = [rng.getrandbits(8) for _ in range(3)]
    for b in data:
        await c.push(0, b)
    # SPI mode 2 generated on chip, lane 1
    await serv_run(c, 3, 1, [2, 7])
    await c.lane_write(1, R_CTRL, CTRL_IDLE)
    stx, srx = [rng.getrandbits(8) for _ in range(2)], [rng.getrandbits(8) for _ in range(2)]
    sl = SpiSlave(2, srx)
    for b in stx:
        await c.push(1, b)

    def obs(ch):
        mon.feed(ch.uio(0))
        ch.ext_drive(6, sl.feed(ch.uio(4), ch.uio(5), ch.uio(7)))

    c.observers.append(obs)
    await c.start_lane(0)
    await c.start_lane(1)
    await c.wait_done(0, gap=60)
    st1 = await c.wait_done(1, gap=60)
    await c.idle(600)
    c.observers.clear()
    assert [f["byte"] for f in mon.frames] == data and all(f["parity_ok"] for f in mon.frames)
    assert sl.rx_bytes == stx and [await c.pop(1) for _ in range(status_rxcount(st1))] == srx
    dut._log.info("SERV-generated UART 8E1 + SPI mode 2 programs ran correctly on real pins")
