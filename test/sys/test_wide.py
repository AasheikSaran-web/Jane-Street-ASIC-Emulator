"""Wide-lane protocols: SPI dual/quad, I2S TX/RX (16-bit), I2C target (write and read roles)."""
import random

import cocotb

import programs_x as X
from chiplib import *
from protocol_models import I2cMasterModel, I2sCodecTx, I2sReceiver, QspiSlave

PMX_STRAIGHT = 0x87654321          # lane X pin k -> pad k (uio[k])


async def setup(c):
    await c.write(0x0C5, PMX_STRAIGHT)


async def xrun(c, rx_expected=None, tx=(), gap=15, max_iter=3000, collect=True):
    """start lane X, feed TX FIFO, drain RX FIFO concurrently until it halts."""
    rest = list(tx)
    for b in rest[:4]:
        await c.xwrite(4, b)
    rest = rest[4:]
    await c.xwrite(R_CTRL, CTRL_START)
    out = []
    for _ in range(max_iter):
        st = await c.xread(R_CTRL)
        if status_rxcount(st):
            out.append(await c.xread(4))
        if rest and status_txcount(st) < 3:
            await c.xwrite(4, rest.pop(0))
        if not (st & ST_BUSY) and not rest:
            break
    st = await c.xread(R_CTRL)
    out += [await c.xread(4) for _ in range(status_rxcount(st))]
    return out, st


# --------------------------------------------------------------- SPI dual/quad
@cocotb.test()
async def spi_dual_quad_write_and_read(dut):
    c = Chip(dut)
    await c.start()
    await setup(c)
    rng = random.Random(121)
    for width in (2, 4):
        for half in (6, 4):
            # ---- write
            await c.load_x(X.spi_multi_write(width, half))
            sl = QspiSlave(width, "write")

            def obs(ch):
                io = sum(ch.uio(2 + i) << i for i in range(width))
                sl.feed(ch.uio(0), ch.uio(1), io)

            c.observers.append(obs)
            data = [rng.getrandbits(8) for _ in range(4)]
            _, st = await xrun(c, tx=data)
            await c.idle(30)
            c.observers.remove(obs)
            assert sl.rx == data, f"x{width} write half={half}: {sl.rx} != {data}"
            assert sl.cs_frames == 1
            per = [b - a for (a, sa), (b, sb) in zip(sl.edges, sl.edges[1:]) if sa == 0 and sb == 1]
            # ---- read
            await c.load_x(X.spi_multi_read(width, half))
            sl = QspiSlave(width, "read", tx=[rng.getrandbits(8) for _ in range(4)])

            def obs2(ch):
                d = sl.feed(ch.uio(0), ch.uio(1), 0)
                for i in range(width):
                    ch.ext_drive(2 + i, None if d is None else (d >> i) & 1)

            c.observers.append(obs2)
            got, st = await xrun(c, tx=[0, 0, 0, 0])
            await c.idle(30)
            c.observers.remove(obs2)
            for i in range(width):
                c.ext_drive(2 + i, None)
            assert got == sl.tx, f"x{width} read half={half}: {got} != {sl.tx}"
        dut._log.info(f"SPI x{width} ({'dual' if width == 2 else 'quad'}): 4-byte write and read at SCK half-period 6 and 4 clocks, CS held, nibble order OK")


# ------------------------------------------------------------------------ I2S
@cocotb.test()
async def i2s_tx_and_rx_16bit(dut):
    c = Chip(dut)
    await c.start()
    await setup(c)
    rng = random.Random(131)
    H = 12
    # ---- TX
    samples = [rng.getrandbits(16) for _ in range(6)] + [0x0000, 0xFFFF, 0x8000, 0x7FFF]
    fifo = [b for v in samples for b in (v >> 8, v & 0xFF)]
    await c.load_x(X.i2s_tx(H))
    rxm = I2sReceiver()
    c.observers.append(lambda ch: rxm.feed(ch.uio(0), ch.uio(1), ch.uio(2)))
    _, st = await xrun(c, tx=fifo)
    await c.idle(8 * H)
    c.observers.clear()
    got = [w for _, w in rxm.words]
    chans = "".join(ch for ch, _ in rxm.words)
    assert not rxm.errors, rxm.errors
    assert got[-len(samples):] == samples or got[:len(samples)] == samples, f"{got} != {samples}"
    assert chans.startswith("LR") or chans.startswith("RL")
    assert rxm.periods() == [2 * H], f"BCLK period not constant: {rxm.periods()}"
    # ---- RX (we are BCLK/WS master, the codec drives SD)
    await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    rsamples = [rng.getrandbits(16) for _ in range(5)] + [0xFFFF, 0x0001]
    codec = I2sCodecTx(rsamples)

    def obs(ch):
        sd = codec.feed(ch.uio(0), ch.uio(1))
        ch.ext_drive(2, sd)

    await c.load_x(X.i2s_rx(H))
    c.observers.append(obs)
    await c.xwrite(R_CTRL, CTRL_START)
    got = []
    for _ in range(2000):
        st = await c.xread(R_CTRL)
        for _ in range(status_rxcount(st)):
            got.append(await c.xread(4))
        if len(got) >= 2 * len(rsamples):
            break
    c.observers.clear()
    c.ext_drive(2, None)
    await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    words = [got[i] << 8 | got[i + 1] for i in range(0, len(got) - 1, 2)]
    assert not codec.errors, codec.errors
    assert words[:len(rsamples)] == rsamples, f"{[hex(w) for w in words]} != {[hex(w) for w in rsamples]}"
    dut._log.info(f"I2S 16-bit stereo: TX of {len(samples)} words and RX of {len(rsamples)} words, WS one BCLK ahead of each MSB, "
                  f"BCLK period constant {2 * H} clocks")


# ------------------------------------------------------------------ I2C target
async def i2c_env(c, ops, q, slave_setup):
    m = I2cMasterModel(ops, q)

    def obs(ch):
        sda_p, scl_p = m.tick(ch.uio(0), ch.uio(1))
        ch.ext_drive(0, 0 if sda_p else None)
        ch.ext_drive(1, 0 if scl_p else None)

    c.observers.append(obs)
    return m, obs


async def drain_until(c, m, got, limit=6000):
    for _ in range(limit):
        st = await c.xread(R_CTRL)
        for _ in range(status_rxcount(st)):
            got.append(await c.xread(4))
        if m.done:
            break
        await c.idle(10)
    await c.idle(200)
    st = await c.xread(R_CTRL)
    got += [await c.xread(4) for _ in range(status_rxcount(st))]


@cocotb.test()
async def i2c_target_write_role(dut):
    c = Chip(dut)
    await c.start()
    await setup(c)
    ADDR = 0x50
    for q in (12, 40):
        await c.load_x(X.i2c_target_write(ADDR))
        await c.xwrite(R_CTRL, CTRL_START)
        ops = [("start",), ("write", ADDR << 1), ("write", 0xDE), ("write", 0xAD), ("write", 0xBE), ("stop",),
               ("start",), ("write", 0x51 << 1), ("write", 0x99), ("stop",),                 # other address
               ("start",), ("write", (ADDR << 1) | 1), ("stop",),                           # read request: not served
               ("start",), ("write", ADDR << 1), ("write", 0x11), ("rstart",), ("write", ADDR << 1), ("write", 0x22), ("stop",)]
        m, obs = await i2c_env(c, ops, q, None)
        got = []
        await drain_until(c, m, got)
        c.observers.remove(obs)
        c.ext_drive(0, None)
        c.ext_drive(1, None)
        assert got == [0xDE, 0xAD, 0xBE, 0x11, 0x22], f"q={q}: target received {[hex(x) for x in got]}"
        assert m.acks == [True, True, True, True,       # addr + 3 data
                          False, False,                 # wrong address: NACK (+ byte not acked)
                          False,                        # read request NACKed
                          True, True, True, True], f"q={q}: acks {m.acks}"
        await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    dut._log.info("I2C TARGET (write role): address match + ACK, 3-byte write, wrong address NACK, read request NACK, "
                  "repeated START + second write, STOP handling - at controller timing q=12 and q=40")


@cocotb.test()
async def i2c_target_read_role(dut):
    c = Chip(dut)
    await c.start()
    await setup(c)
    ADDR = 0x2A
    for q in (12, 40):
        await c.load_x(X.i2c_target_read(ADDR))
        for b in (0xC3, 0x5A, 0x81, 0x3C):
            await c.xwrite(4, b)
        await c.xwrite(R_CTRL, CTRL_START)
        ops = [("start",), ("write", (ADDR << 1) | 1), ("read", True), ("read", True), ("read", False), ("stop",),
               ("start",), ("write", (0x2B << 1) | 1), ("stop",),                           # other address
               ("start",), ("write", ADDR << 1), ("stop",)]                                 # write request: not served
        m, obs = await i2c_env(c, ops, q, None)
        got = []
        await drain_until(c, m, got)
        c.observers.remove(obs)
        c.ext_drive(0, None)
        c.ext_drive(1, None)
        assert m.reads == [0xC3, 0x5A, 0x81], f"q={q}: controller read {[hex(x) for x in m.reads]}"
        assert m.acks == [True, False, False], f"q={q}: acks {m.acks}"
        await c.xwrite(R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
    dut._log.info("I2C TARGET (read role): address match, 3 bytes served from the TX FIFO (ACK, ACK, NACK ends), "
                  "other address and write request not acknowledged - q=12 and q=40")
