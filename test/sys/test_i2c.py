import random

import cocotb

import programs as P
from chiplib import *
from protocol_models import I2cSlave

LANE = 0       # lane0: p0 SDA uio0, p1 SCL uio1 (open drain)


class Bus:
    """Hooks an I2C slave (and optional extra SDA-pulling 'other master') to the pads."""

    def __init__(self, c, slave, rng=None, sda_i=0, scl_i=1):
        self.c, self.slave = c, slave
        self.sda_i, self.scl_i = sda_i, scl_i
        self.scl_edges = []          # (clock, level) of resolved SCL
        self.pscl = 1
        self.t = 0
        self.extra_sda = lambda t, sda, scl: 0     # returns 1 to pull SDA low
        c.observers.append(self.obs)

    def obs(self, ch):
        sda, scl = ch.uio(self.sda_i), ch.uio(self.scl_i)
        oe, out = int(ch.dut.uio_oe.value), int(ch.dut.uio_out.value)
        scl_chip = (out >> self.scl_i & 1) if (oe >> self.scl_i & 1) else 1
        sda_p, scl_p = self.slave.tick(sda, scl, scl_chip)
        sda_p |= self.extra_sda(self.t, sda, scl)
        ch.ext_drive(self.sda_i, 0 if sda_p else None)
        ch.ext_drive(self.scl_i, 0 if scl_p else None)
        if scl != self.pscl:
            self.scl_edges.append((self.t, scl))
        self.pscl = scl
        self.t += 1

    def detach(self):
        self.c.observers.remove(self.obs)
        self.c.ext_drive(self.sda_i, None)
        self.c.ext_drive(self.scl_i, None)


async def run(c, prog_text, push=(), chain=True, lane=None):
    lane = LANE if lane is None else lane
    prog = await c.load(lane, prog_text, chain=chain)
    for b in push:
        await c.push(lane, b)
    await c.start_lane(lane)
    st = await c.wait_done(lane, gap=15)
    rx = [await c.pop(lane) for _ in range(status_rxcount(st))]
    return prog, st, rx


async def first(c, prog_text):
    """first program after reset: a clean (non-chained) load"""
    return await run(c, prog_text, chain=False)


@cocotb.test()
async def i2c_write_read_repeated_start_stop(dut):
    c = Chip(dut)
    await c.start()
    div = 8
    slave = I2cSlave(0x50, read_data=[0x11, 0x22, 0x33, 0x44])
    bus = Bus(c, slave)
    # ---- write transaction: START, [addr+W, d0, d1, d2], STOP
    p, st, _ = await first(c, P.i2c_start(div))
    p, st, _ = await run(c, P.i2c_write_bytes(div), [0x50 << 1, 0xDE, 0xAD, 0xBE])
    assert status_pc(st) == p.labels["end"], f"write ended at {status_pc(st)}"
    p, st, _ = await run(c, P.i2c_stop(div))
    await c.idle(50)
    assert slave.txns and slave.txns[0]["addr"] == 0x50 and slave.txns[0]["rw"] == 0
    assert slave.txns[0]["data"] == [0xDE, 0xAD, 0xBE] and not slave.txns[0]["nack"], slave.txns
    assert slave.starts == 1 and slave.stops == 1
    # ---- register-read: START, [addr+W, reg], RSTART, [addr+R], read 3, STOP
    await run(c, P.i2c_start(div))
    await run(c, P.i2c_write_bytes(div), [0x50 << 1, 0x07])
    await run(c, P.i2c_start(div, repeated=True))
    await run(c, P.i2c_write_bytes(div), [(0x50 << 1) | 1])
    p, st, rx = await run(c, P.i2c_read_bytes(div), [0, 0, 0])
    assert rx == [0x11, 0x22, 0x33], f"read data {rx}"
    await run(c, P.i2c_stop(div))
    await c.idle(50)
    t = slave.txns
    assert t[1]["data"] == [0x07] and t[1]["rw"] == 0
    assert t[2]["rw"] == 1 and t[2]["data"] == [0x11, 0x22, 0x33] and t[2]["nack"], t[2]
    assert slave.starts == 3 and slave.stops == 2, (slave.starts, slave.stops)
    dut._log.info("I2C: write, register read with repeated START, master NACK of last byte, STOP OK")
    bus.detach()


@cocotb.test()
async def i2c_clock_stretching(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(3)
    slave = I2cSlave(0x2A, read_data=[0xC3, 0x5A], stretch=60, rng=rng)
    bus = Bus(c, slave)
    div = 5
    await first(c, P.i2c_start(div))
    p, st, _ = await run(c, P.i2c_write_bytes(div), [0x2A << 1, 0x01, 0x02, 0x03, 0x04])
    # FIFO is 4 deep: the 5th byte is refilled while running? (we pushed 5 -> overflow flag)
    await run(c, P.i2c_stop(div))
    await run(c, P.i2c_start(div))
    p, st, rx = await run(c, P.i2c_write_bytes(div), [(0x2A << 1) | 1])
    p, st, rx = await run(c, P.i2c_read_bytes(div), [0, 0])
    await run(c, P.i2c_stop(div))
    await c.idle(50)
    assert slave.stretched > 200, f"slave barely stretched ({slave.stretched})"
    assert rx == [0xC3, 0x5A], f"stretched read: {rx}"
    assert slave.txns[0]["data"] == [0x01, 0x02, 0x03], slave.txns[0]   # 4-deep FIFO kept addr + 3
    dut._log.info(f"I2C clock stretching: {slave.stretched} stretched clocks tolerated, data intact")
    bus.detach()


@cocotb.test()
async def i2c_nack_paths_and_arbitration(dut):
    c = Chip(dut)
    await c.start()
    div = 6
    # ---- address NACK
    slave = I2cSlave(0x33)
    bus = Bus(c, slave)
    await first(c, P.i2c_start(div))
    p, st, _ = await run(c, P.i2c_write_bytes(div), [0x77 << 1, 0xAA])
    assert status_pc(st) == p.labels["nack"], f"address NACK must halt at nack (pc={status_pc(st)})"
    assert status_txcount(st) == 1, "unsent byte stays queued after a NACK halt"
    await c.lane_write(LANE, R_CTRL, CTRL_FLUSH)          # host flushes after an error halt
    await run(c, P.i2c_stop(div))
    await c.idle(40)
    assert slave.txns[0]["nack"] and slave.txns[0]["data"] == []
    bus.detach()
    # ---- data NACK on 2nd byte
    slave = I2cSlave(0x33, nack_write_index=1)
    bus = Bus(c, slave)
    await run(c, P.i2c_start(div), chain=True)
    p, st, _ = await run(c, P.i2c_write_bytes(div), [0x33 << 1, 0x01, 0x02, 0x03])
    assert status_pc(st) == p.labels["nack"], f"data NACK must halt at nack (pc={status_pc(st)})"
    await c.lane_write(LANE, R_CTRL, CTRL_FLUSH)
    await run(c, P.i2c_stop(div))
    await c.idle(40)
    assert slave.txns[0]["data"] == [0x01, 0x02], f"bytes after the NACK must not be sent: {slave.txns} starts={slave.starts} stops={slave.stops}"
    bus.detach()
    # ---- arbitration loss: another master pulls SDA low while we send a 1
    slave = I2cSlave(0x33)
    bus = Bus(c, slave)
    rising = {"n": 0, "p": 1, "armed": False}

    def other_master(t, sda, scl):
        if scl and not rising["p"]:
            rising["n"] += 1
        rising["p"] = scl
        # during the 2nd data byte's 3rd bit (rising edge #8+9+3=20) hold SDA low
        return 1 if 19 <= rising["n"] <= 20 else 0

    await run(c, P.i2c_start(div), chain=True)
    bus.extra_sda = other_master
    p, st, _ = await run(c, P.i2c_write_bytes(div), [0x33 << 1, 0xFF, 0xFF])
    assert status_pc(st) == p.labels["arb"], f"lost arbitration must halt at arb (pc={status_pc(st)})"
    await c.lane_write(LANE, R_CTRL, CTRL_FLUSH)
    bus.extra_sda = lambda t, s, c_: 0
    await c.idle(30)
    assert c.uio(0) == 1 and c.uio(1) == 1, "after losing arbitration the chip must release both lines"
    dut._log.info("I2C: address NACK, data NACK (rest of write aborted), arbitration loss (lines released) OK")
    bus.detach()


@cocotb.test()
async def i2c_timing_100k_and_400k(dut):
    c = Chip(dut)
    await c.start()
    slave = I2cSlave(0x10)
    bus = Bus(c, slave)
    res = {}
    for name, div, tlow_min, thigh_min in [("100kHz", 150, 4.7e-6, 4.0e-6), ("400kHz", 40, 1.3e-6, 0.6e-6)]:
        bus.scl_edges.clear()
        await run(c, P.i2c_start(div), chain=(name != "100kHz"))
        await run(c, P.i2c_write_bytes(div), [0x10 << 1, 0x5A])
        await run(c, P.i2c_stop(div))
        e = bus.scl_edges
        lows = [b[0] - a[0] for a, b in zip(e, e[1:]) if a[1] == 0 and b[1] == 1]
        highs = [b[0] - a[0] for a, b in zip(e, e[1:]) if a[1] == 1 and b[1] == 0]
        clk = 60e6
        tl, th = min(lows) / clk, min(highs) / clk
        rises = [t for t, l in e if l == 1]
        per = min(b - a for a, b in zip(rises, rises[1:])) / clk
        assert tl >= tlow_min and th >= thigh_min, f"{name}: tLOW={tl*1e6:.2f}us tHIGH={th*1e6:.2f}us"
        res[name] = (round(tl * 1e6, 2), round(th * 1e6, 2), round(1 / per / 1e3, 1))
    dut._log.info(f"I2C timing at 60 MHz clk (min tLOW us, min tHIGH us, SCL kHz): {res}")
    bus.detach()
