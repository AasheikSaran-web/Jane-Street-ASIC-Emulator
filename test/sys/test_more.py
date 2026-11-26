"""Additional roles/protocols: SPI slave (4 modes), SPI LSB-first, UART break,
JTAG master (TAP walk, IDCODE, IR/DR scans, BYPASS), 1-Wire master."""
import random

import cocotb

import programs as P
from chiplib import *
from protocol_models import (JtagTap, OneWireSlave, SpiMasterModel, SpiSlave, UartMonitor,
                             crc8_maxim, uart_levels)
from test_uart import run_rx


# ------------------------------------------------------------- SPI slave
async def spi_slave_run(c, mode, half, master_tx, slave_tx, lsb=False):
    await c.load(1, P.spi_slave(mode))
    m = SpiMasterModel(mode, half, master_tx, lsb)

    def obs(ch):
        sck, mosi, cs = m.tick(ch.uio(5))
        ch.ext_drive(4, sck)
        ch.ext_drive(6, mosi)
        ch.ext_drive(7, cs)

    c.observers.append(obs)
    for b in slave_tx:
        await c.push(1, b)
    await c.start_lane(1)
    for _ in range(4000):
        if m.done:
            break
        await c.idle(20)
    ok = True
    st = await c.status(1)
    for _ in range(200):
        if not (st & ST_BUSY):
            break
        await c.idle(20)
        st = await c.status(1)
    if st & ST_BUSY:                       # missed an edge at too-high SCK: lane waits forever
        ok = False
        await c.lane_write(1, R_CTRL, CTRL_ABORT)
        st = await c.status(1)
    c.observers.remove(obs)
    for i in (4, 6, 7):
        c.ext_drive(i, None)
    rx = [await c.pop(1) for _ in range(status_rxcount(st))]
    await c.lane_write(1, R_CTRL, CTRL_FLUSH | CTRL_CLEAR)
    return m, rx, st


@cocotb.test()
async def spi_slave_all_modes(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(61)
    for mode in range(4):
        for half in (24, 12):
            n = rng.randint(1, 4)
            mtx = [rng.getrandbits(8) for _ in range(n)]
            stx = [rng.getrandbits(8) for _ in range(n)]
            m, rx, st = await spi_slave_run(c, mode, half, mtx, stx)
            assert rx == mtx, f"mode{mode} half={half}: slave received {rx} != {mtx}"
            assert m.rx == stx, f"mode{mode} half={half}: master received {m.rx} != {stx}"
        dut._log.info(f"SPI SLAVE mode {mode}: 1-4 bytes full duplex at half-period 24/12 clocks OK")


@cocotb.test()
async def spi_slave_speed_limit(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(62)
    res = {}
    for half in (10, 8, 6, 5, 4):
        good = 0
        for mode in range(4):
            mtx = [rng.getrandbits(8) for _ in range(2)]
            stx = [rng.getrandbits(8) for _ in range(2)]
            m, rx, st = await spi_slave_run(c, mode, half, mtx, stx)
            good += (rx == mtx and m.rx == stx)
        res[half] = good
    dut._log.info(f"SPI SLAVE speed probe (SCK half period in clocks -> modes OK of 4): {res}")


@cocotb.test()
async def spi_master_lsb_first(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(63)
    for mode in range(4):
        tx = [rng.getrandbits(8) for _ in range(3)]
        stx = [rng.getrandbits(8) for _ in range(3)]
        await c.load(1, P.spi_master(mode, 8, lsb_first=True))
        sl = SpiSlave(mode, stx, lsb=True)

        def obs(ch):
            ch.ext_drive(6, sl.feed(ch.uio(4), ch.uio(5), ch.uio(7)))

        c.observers.append(obs)
        for b in tx:
            await c.push(1, b)
        await c.start_lane(1)
        st = await c.wait_done(1)
        await c.idle(20)
        c.observers.remove(obs)
        rx = [await c.pop(1) for _ in range(status_rxcount(st))]
        assert sl.rx_bytes == tx and rx == stx, f"LSB mode{mode}: {sl.rx_bytes} {rx}"
    dut._log.info("SPI master LSB-first, modes 0-3 OK")


# ------------------------------------------------------------ UART break
@cocotb.test()
async def uart_break_tx_and_rx(dut):
    c = Chip(dut)
    await c.start()
    div = 20
    await c.load(0, P.uart_break(div, 12))
    low = {"n": 0, "max": 0}

    def obs(ch):
        if ch.uio(0) == 0:
            low["n"] += 1
            low["max"] = max(low["max"], low["n"])
        else:
            low["n"] = 0

    c.observers.append(obs)
    await c.start_lane(0)
    await c.wait_done(0)
    await c.idle(60)
    c.observers.remove(obs)
    assert abs(low["max"] - 12 * div) <= 2, f"break lasted {low['max']} clocks, want {12 * div}"
    # RX: a break must be reported as a framing error, never as data
    hd = 10
    lv = [1] * 100 + [0] * (14 * 2 * hd) + [1] * 100
    got, st = await run_rx(c, hd, 8, None, lv, 0)
    from test_uart import LAST_RX
    assert got == [] and status_pc(st) == LAST_RX.labels["ferr"], f"break on RX: got={got} pc={status_pc(st)}"
    dut._log.info("UART BREAK: TX holds low exactly 12 bit times; RX flags it as a framing error (no data pushed)")


# ------------------------------------------------------------------ JTAG
def tms_bytes(bits):
    assert len(bits) % 8 == 0
    return [sum(b << i for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits), 8)]


async def jtag_tms(c, bits, first=False):
    await c.load(0, P.jtag_tms(4), chain=not first)
    for b in tms_bytes(bits):
        await c.push(0, b)
    await c.start_lane(0)
    await c.wait_done(0, gap=30)


async def jtag_data(c, tdi_bytes):
    await c.load(0, P.jtag_data(4), chain=True)
    for b in tdi_bytes:
        await c.push(0, b)
    await c.start_lane(0)
    st = await c.wait_done(0, gap=40)
    return [await c.pop(0) for _ in range(status_rxcount(st))]


@cocotb.test()
async def jtag_master_tap_walk_idcode_ir_dr_bypass(dut):
    c = Chip(dut)
    await c.start()
    tap = JtagTap(0x4BA00477)

    def obs(ch):
        ch.ext_drive(3, tap.feed(ch.uio(0), ch.uio(1), ch.uio(2)))

    c.observers.append(obs)
    # TLR -> RTI -> SELDR -> CAPDR -> SHDR (front-pad TMS=1 stays in Test-Logic-Reset)
    await jtag_tms(c, [1] * 7 + [1, 1, 1, 1, 1, 0, 1, 0, 0], first=True)
    assert tap.state == "SHDR", tap.state
    rx = await jtag_data(c, [0, 0, 0, 0])                 # read 32-bit IDCODE
    idc = sum(b << (8 * i) for i, b in enumerate(rx))
    assert idc == 0x4BA00477, f"IDCODE {idc:#x}"
    assert tap.state == "EX1DR"
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])            # Update-DR -> RTI
    assert tap.state == "RTI"
    # IR scan: select USER (0x10); capture pattern 00001 must come out first
    await jtag_tms(c, [0, 0, 0, 0, 1, 1, 0, 0])            # RTI->SELDR->SELIR->CAPIR->SHIR
    assert tap.state == "SHIR", tap.state
    rx = await jtag_data(c, [0x10 << 3])                   # 3 pad bits then 5 IR bits
    assert rx[0] & 0x1F == 0x01, f"IR capture {rx[0]:#x}"
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])            # Update-IR -> RTI
    assert tap.state == "RTI" and tap.inst == 0x10
    # DR write 0xBEEF into the USER register, then read it back
    await jtag_tms(c, [0, 0, 0, 0, 0, 1, 0, 0])
    rx = await jtag_data(c, [0xEF, 0xBE])
    assert rx == [0x00, 0x00], f"old USER value {rx}"
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    assert tap.user == 0xBEEF, hex(tap.user)
    await jtag_tms(c, [0, 0, 0, 0, 0, 1, 0, 0])
    rx = await jtag_data(c, [0, 0])
    assert rx == [0xEF, 0xBE], f"USER readback {rx}"
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    # BYPASS (0x1F): TDO is TDI delayed by exactly one bit
    await jtag_tms(c, [0, 0, 0, 0, 1, 1, 0, 0])
    await jtag_data(c, [0x1F << 3])
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    await jtag_tms(c, [0, 0, 0, 0, 0, 1, 0, 0])
    pat = [0xA5, 0x3C]
    rx = await jtag_data(c, pat)
    x = pat[0] | pat[1] << 8
    got = rx[0] | rx[1] << 8
    assert got == (x << 1) & 0xFFFF, f"BYPASS delay: {got:#06x} vs {(x << 1) & 0xFFFF:#06x}"
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    assert tap.state == "RTI"
    dut._log.info(f"JTAG master: TAP walk ({len(tap.trail)} TCKs), IDCODE 0x4BA00477, IR capture/scan, 16-bit DR write+readback, BYPASS delay OK")


# ---------------------------------------------------------------- 1-Wire
@cocotb.test()
async def onewire_master_reset_presence_read_rom_crc8(dut):
    c = Chip(dut)
    await c.start()
    rom7 = [0x28, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66]
    dev = OneWireSlave(rom7)

    def obs(ch):
        pull = dev.tick(ch.uio(0))
        ch.ext_drive(0, 0 if pull else None)

    c.observers.append(obs)
    await c.load(0, P.onewire_reset(), chain=False)
    await c.start_lane(0)
    st = await c.wait_done(0, gap=200)
    pres = await c.pop(0)
    assert (pres & 0x80) == 0, f"presence not detected ({pres:#x})"
    assert dev.resets == 1
    await c.load(0, P.onewire_write(), chain=True)
    await c.push(0, 0x33)
    await c.start_lane(0)
    await c.wait_done(0, gap=100)
    assert dev.cmds == [0x33], dev.cmds
    got = []
    for _ in range(2):
        await c.load(0, P.onewire_read(), chain=True)
        for _ in range(4):
            await c.push(0, 0)
        await c.start_lane(0)
        st = await c.wait_done(0, gap=100)
        got += [await c.pop(0) for _ in range(status_rxcount(st))]
    assert got == dev.rom, f"ROM read {got} != {dev.rom}"
    # CRC-8 over all 8 bytes must be 0: computed by the CHIP's CRC engine (poly 0x8C)
    await crc_configure(c, 8, 0x31, refin=True, refout=True)      # CRC-8/MAXIM
    await c.write(0x0D0, 0)
    for b in got:
        await c.write(0x0D1, b)
    while (await c.read(0x0D2)) & 1:
        pass
    assert (await c.read(0x0D0)) & 0xFF == 0, "HW CRC-8 residue of the ROM id must be 0"
    assert crc8_maxim(got[:7]) == got[7]
    dut._log.info(f"1-Wire: reset/presence, WRITE 0x33, READ 64-bit ROM {bytes(got).hex()} - CRC-8 verified by the chip's own CRC unit")
