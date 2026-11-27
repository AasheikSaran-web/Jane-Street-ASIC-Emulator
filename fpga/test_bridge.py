"""FPGA path in simulation: a PC-side UART talks to the bridge, which drives the chip's host port.
Same byte protocol as fpga/board.py uses on real hardware."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

import programs as P
import uasm

CPB = 60


class Uart:
    def __init__(self, dut):
        self.dut = dut
        self.rx = []
        cocotb.start_soon(self._mon())

    async def _mon(self):
        d = self.dut
        while True:
            await RisingEdge(d.clk)
            if int(d.txd.value) == 0:
                for _ in range(CPB + CPB // 2 - 1):
                    await RisingEdge(d.clk)
                v = 0
                for i in range(8):
                    v |= int(d.txd.value) << i
                    for _ in range(CPB):
                        await RisingEdge(d.clk)
                self.rx.append(v)

    async def send(self, b):
        d = self.dut
        for bit in [0] + [(b >> i) & 1 for i in range(8)] + [1]:
            d.rxd.value = bit
            for _ in range(CPB):
                await RisingEdge(d.clk)

    async def recv(self, n):
        for _ in range(n * CPB * 12 + 5000):
            if len(self.rx) >= n:
                break
            await RisingEdge(self.dut.clk)
        assert len(self.rx) >= n, f"expected {n} bytes, got {self.rx}"
        out, self.rx = self.rx[:n], self.rx[n:]
        return out

    async def write(self, addr, data):
        for b in [1, addr >> 8, addr & 0xFF] + [(data >> s) & 0xFF for s in (24, 16, 8, 0)]:
            await self.send(b)
        assert await self.recv(1) == [0xAA]

    async def read(self, addr):
        for b in [2, addr >> 8, addr & 0xFF]:
            await self.send(b)
        r = await self.recv(4)
        return int.from_bytes(bytes(r), "big")


@cocotb.test()
async def bridge_reads_and_writes(dut):
    cocotb.start_soon(Clock(dut.clk, 16, unit="ns").start())
    dut.rst_n.value = 0
    dut.rxd.value = 1
    for _ in range(10):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(10):
        await RisingEdge(dut.clk)
    u = Uart(dut)
    assert await u.read(0xC2) == 0x50454D31, "chip ID over UART"
    for v in (0xCAFEBABE, 0x12345678, 0, 0xFFFFFFFF):
        await u.write(0xC3, v)
        assert await u.read(0xC3) == v
    # a real lane program through the bridge: UART TX on lane 0 (uio0) looped by an external wire to lane 1 RX (uio4)
    prog = uasm.assemble(P.uart_tx(60))
    await u.write(0x000, 0x1 | 0x4 | 0x8 | 0x2)
    for reg, val in prog.config_writes():
        await u.write(reg, val)
    for i, w in enumerate(prog.words):
        await u.write(0x10 + i, w)
    await u.write(0x000, 0x10)
    sent = [0x55, 0xA3, 0x7E]
    for b in sent:
        await u.write(0x004, b)
    levels = []

    async def rec():
        while True:
            await RisingEdge(dut.clk)
            levels.append((int(dut.pad_out.value) & 1) if int(dut.pad_oe.value) & 1 else 1)

    cocotb.start_soon(rec())
    await u.write(0x000, 0x1)
    for _ in range(60 * 10 * 6):
        await RisingEdge(dut.clk)
    got, i = [], 0
    while i < len(levels) - 60 * 10:
        if levels[i] == 0:
            v = sum(levels[i + 60 + 60 * k + 30] << k for k in range(8))
            got.append(v)
            i += 60 * 10
        else:
            i += 1
    assert got[:3] == sent, got
    dut._log.info("FPGA bridge: chip ID, register write/read and a UART TX lane program all work over the PC UART protocol")


async def crc32(u, data):
    await u.write(0xD4, 31 | 1 << 5 | 1 << 6 | 7 << 7)
    await u.write(0xD3, 0x04C11DB7)
    await u.write(0xD0, 0xFFFFFFFF)
    for d in data:
        await u.write(0xD1, d)
        while await u.read(0xD2) & 1:
            pass
    return (await u.read(0xD0)) ^ 0xFFFFFFFF


@cocotb.test()
async def selftest_sequence_with_jumper(dut):
    """The exact sequence of fpga/selftest.py, with the JA1-JA7 jumper modelled as a wire."""
    cocotb.start_soon(Clock(dut.clk, 16, unit="ns").start())
    dut.rst_n.value = 0
    dut.rxd.value = 1
    for _ in range(10):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(10):
        await RisingEdge(dut.clk)

    async def jumper():                      # uio0 (lane0 p0) -> uio4 (lane1 p0)
        while True:
            await RisingEdge(dut.clk)
            lvl = (int(dut.pad_out.value) & 1) if int(dut.pad_oe.value) & 1 else 1
            dut.ext_en.value = 0x10
            dut.ext_val.value = 0xFF if lvl else 0xEF

    cocotb.start_soon(jumper())
    u = Uart(dut)
    assert await u.read(0xC2) == 0x50454D31
    assert await crc32(u, b"123456789") == 0xCBF43926
    async def loop(div, sent):
        pr = uasm.assemble(P.uart_rx(div // 2))
        await u.write(0x040, 0x1 | 0x4 | 0x8 | 0x2)
        for reg, val in pr.config_writes():
            await u.write(0x040 + reg, val)
        for i, w in enumerate(pr.words):
            await u.write(0x040 + 0x10 + i, w)
        await u.write(0x040, 0x10)
        await u.write(0x040, 0x1)
        pt = uasm.assemble(P.uart_tx(div))
        await u.write(0x000, 0x1 | 0x4 | 0x8 | 0x2)
        for reg, val in pt.config_writes():
            await u.write(reg, val)
        for i, w in enumerate(pt.words):
            await u.write(0x10 + i, w)
        await u.write(0x000, 0x10)
        for x in sent[:4]:
            await u.write(0x004, x)
        await u.write(0x000, 0x1)
        rest = sent[4:]
        got = []
        while rest or (await u.read(0x000)) & 1:
            if rest and ((await u.read(0x000)) >> 9) & 7 < 3:
                await u.write(0x004, rest.pop(0))
            for _ in range(((await u.read(0x040)) >> 12) & 7):
                got.append(await u.read(0x044))
        for _ in range(400):
            n = ((await u.read(0x040)) >> 12) & 7
            for _ in range(n):
                got.append(await u.read(0x044))
            if len(got) >= len(sent):
                break
        await u.write(0x040, 2 | 4 | 8)
        return got

    assert await loop(60, [0x55, 0xA3, 0x7E, 0xFF]) == [0x55, 0xA3, 0x7E, 0xFF]
    d6 = [0x55, 0xA3, 0x7E, 0x00, 0xFF, 0x81]
    assert await loop(1000, d6) == d6
    dut._log.info("FPGA self-test sequence: ID, CRC-32 check value and a UART TX->RX loopbacks at 1 Mbaud (4 bytes) and 60 kbaud (6 bytes streamed) pass in simulation")
