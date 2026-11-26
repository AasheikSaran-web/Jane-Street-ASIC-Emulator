"""Chip-level cocotb driver: speaks the real nibble host protocol."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

import uasm
import uasmx

LANE_BASE = [0x000, 0x040, 0x080]
R_CTRL, R_DIV, R_CFG, R_IDLE, R_FIFO = 0, 1, 2, 3, 4
CTRL_START, CTRL_ABORT, CTRL_FLUSH, CTRL_CLEAR, CTRL_IDLE = 1, 2, 4, 8, 16
ST_BUSY, ST_DONE = 1 << 0, 1 << 1


class Chip:
    def __init__(self, dut):
        self.dut = dut
        self.cycle = 0
        self.observers = []        # callables(chip) run once per clock
        self.ext_en = 0
        self.ext_val = 0xFF
        self.ui_hi = 0             # ui_in[7:5] driven by the test
        self.ui_low = 0            # ui_in[4:0] driven by the host nibble protocol

    # --------------------------------------------------------------- clock
    async def start(self, period_ns=16):
        cocotb.start_soon(Clock(self.dut.clk, period_ns, unit="ns").start())
        self.dut.rst_n.value = 0
        self.dut.ui_in.value = 0
        self.dut.ext_en.value = 0
        self.dut.ext_val.value = 0xFF
        for _ in range(5):
            await RisingEdge(self.dut.clk)
        self.dut.rst_n.value = 1
        await RisingEdge(self.dut.clk)
        cocotb.start_soon(self._observer_loop())

    async def _observer_loop(self):
        while True:
            await RisingEdge(self.dut.clk)
            self.cycle += 1
            for o in list(self.observers):
                o(self)
            self.dut.ext_en.value = self.ext_en
            self.dut.ext_val.value = self.ext_val
            self.dut.ui_in.value = self.ui_low | (self.ui_hi << 5)

    # ------------------------------------------------------- pin helpers
    @property
    def uio_in(self):
        return int(self.dut.uio_in.value)

    @property
    def uo_out(self):
        return int(self.dut.uo_out.value)

    def uio(self, i):
        return (self.uio_in >> i) & 1

    def ext_drive(self, i, val):
        """val: 0/1 drive, None release."""
        if val is None:
            self.ext_en &= ~(1 << i)
        else:
            self.ext_en |= 1 << i
            self.ext_val = (self.ext_val & ~(1 << i)) | (val << i)

    def set_ui_hi(self, i, v):         # ui_in[5+i]
        self.ui_hi = (self.ui_hi & ~(1 << i)) | (v << i)

    # -------------------------------------------------- host nibble bus
    async def _nibs(self, nibs):
        for n in nibs:
            self.ui_low = 0x10 | (n & 0xF)
            self.dut.ui_in.value = self.ui_low | (self.ui_hi << 5)
            await RisingEdge(self.dut.clk)
        self.ui_low = 0
        self.dut.ui_in.value = self.ui_hi << 5

    async def write(self, addr, data):
        n = [1, (addr >> 8) & 0xF, (addr >> 4) & 0xF, addr & 0xF]
        n += [(data >> (28 - 4 * i)) & 0xF for i in range(8)]
        await self._nibs(n)
        for _ in range(3):
            await RisingEdge(self.dut.clk)

    async def read(self, addr):
        await self._nibs([2, (addr >> 8) & 0xF, (addr >> 4) & 0xF, addr & 0xF])
        got = []
        for _ in range(40):
            await RisingEdge(self.dut.clk)
            uo = int(self.dut.uo_out.value)
            if (uo >> 4) & 1:
                got.append(uo & 0xF)
                if len(got) == 8:
                    break
        assert len(got) == 8, "read response did not arrive"
        v = 0
        for g in got:
            v = (v << 4) | g
        await RisingEdge(self.dut.clk)
        return v

    # ------------------------------------------------------- lane helpers
    async def lane_write(self, lane, reg, val):
        await self.write(LANE_BASE[lane] + reg, val)

    async def lane_read(self, lane, reg):
        return await self.read(LANE_BASE[lane] + reg)

    async def load(self, lane, prog, chain=False, **cfg_over):
        """Load a lane program: CSRs + microcode.
        chain=False: abort first and apply the idle pin state (clean start).
        chain=True : the lane keeps its current pin levels (used to chain
        programs such as I2C START -> write -> repeated START -> read -> STOP)."""
        if not chain:
            await self.lane_write(lane, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        else:
            await self.lane_write(lane, R_CTRL, CTRL_CLEAR)
        if isinstance(prog, str):
            prog = uasm.assemble(prog)
        cfg = dict(prog.cfg)
        cfg.update(cfg_over)
        prog.cfg = cfg
        for reg, val in prog.config_writes():
            if chain and reg == R_IDLE:
                continue
            await self.lane_write(lane, reg, val)
        for i, w in enumerate(prog.words):
            await self.lane_write(lane, 0x10 + i, w)
        if not chain:
            await self.lane_write(lane, R_CTRL, CTRL_IDLE)   # apply idle pins
        return prog

    # ---- wide lane X (0x200 block)
    XB = 0x200

    async def xwrite(self, reg, val):
        await self.write(self.XB + reg, val)

    async def xread(self, reg):
        return await self.read(self.XB + reg)

    async def load_x(self, prog, chain=False):
        if isinstance(prog, str):
            prog = uasmx.assemble(prog)
        await self.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR if not chain else CTRL_CLEAR)
        for reg, val in prog.config_writes():
            if chain and reg == R_IDLE:
                continue
            await self.xwrite(reg, val)
        for i, w in enumerate(prog.words):
            await self.xwrite(0x20 + i, w & 0xFFFFFFFF)
            await self.xwrite(0x40 + i, w >> 32)
        if not chain:
            await self.xwrite(R_CTRL, CTRL_IDLE)
        return prog

    async def xwait_done(self, max_polls=6000, gap=20):
        for _ in range(max_polls):
            st = await self.xread(R_CTRL)
            if not (st & ST_BUSY):
                return st
            await self.idle(gap)
        raise AssertionError("lane X did not finish")

    async def push(self, lane, byte):
        await self.lane_write(lane, R_FIFO, byte)

    async def pop(self, lane):
        return await self.lane_read(lane, R_FIFO)

    async def start_lane(self, lane):
        await self.lane_write(lane, R_CTRL, CTRL_START)

    async def status(self, lane):
        return await self.lane_read(lane, R_CTRL)

    async def wait_done(self, lane, max_polls=4000, gap=20):
        for _ in range(max_polls):
            st = await self.status(lane)
            if not (st & ST_BUSY):
                return st
            for _ in range(gap):
                await RisingEdge(self.dut.clk)
        raise AssertionError("lane did not finish")

    async def idle(self, n):
        for _ in range(n):
            await RisingEdge(self.dut.clk)


def status_pc(st):
    return (st >> 16) & 0xF


def status_rxcount(st):
    return (st >> 12) & 7


def status_txcount(st):
    return (st >> 9) & 7


# ---- general CRC engine (Rocksoft model): 0xD0 value, 0xD1 data, 0xD3 poly, 0xD4 cfg
async def crc_configure(c, width, poly, refin=False, refout=False, nbits=8):
    await c.write(0x0D3, poly)
    await c.write(0x0D4, (width - 1) | (int(refin) << 5) | (int(refout) << 6) | ((nbits - 1) << 7))


async def crc_run(c, data, init, xorout=0, width=32):
    await c.write(0x0D0, init)
    for b in data:
        await c.write(0x0D1, b)
    while (await c.read(0x0D2)) & 1:                      # poll busy, as a real host must
        pass
    return ((await c.read(0x0D0)) ^ xorout) & ((1 << width) - 1)
