"""SWD host: line reset, DPIDR read, CTRL/STAT write+readback, parity checks,
WAIT and FAULT acknowledgements."""
import cocotb

import programs as P
import protocols as PR
from chiplib import *
from protocol_models import SwdTarget

H = 4       # SWCLK half period in clocks (~7.5 MHz at 60 MHz)


class Env:
    def __init__(self, c, tgt):
        self.c, self.tgt = c, tgt
        c.observers.append(self.obs)

    def obs(self, ch):
        swclk, swdio = ch.uio(0), ch.uio(1)
        d = self.tgt.feed(swclk, swdio)
        ch.ext_drive(1, d)


async def stream(c, prog, fifo):
    """Feed the TX FIFO and drain the RX FIFO concurrently while the lane runs."""
    await c.load(0, prog, chain=True)
    rest = list(fifo)
    for b in rest[:4]:
        await c.push(0, b)
    rest = rest[4:]
    await c.start_lane(0)
    out = []
    while True:
        st = await c.status(0)
        if status_rxcount(st):
            out.append(await c.pop(0))
        if rest and status_txcount(st) < 3:
            await c.push(0, rest.pop(0))
        if not (st & ST_BUSY) and not rest:
            break
    st = await c.status(0)
    out += [await c.pop(0) for _ in range(status_rxcount(st))]
    await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR)
    return out


async def swd_read(c, apndp, addr23):
    await stream(c, P.swd_out(H), [0x00])                       # idle (SWDIO low)
    rx = await stream(c, P.swd_read(H), [PR.swd_request(apndp, 1, addr23)] + [0] * 5)
    bits = [(b >> i) & 1 for b in rx for i in range(8)]
    ack = bits[0] | bits[1] << 1 | bits[2] << 2
    val = sum(bits[3 + i] << i for i in range(32))
    par = bits[35]
    return ack, val, par


async def swd_write(c, apndp, addr23, value, bad_parity=False):
    await stream(c, P.swd_out(H), [0x00])
    data = PR.swd_write_bytes(value)
    if bad_parity:
        data[4] ^= 1
    rx = await stream(c, P.swd_write(H), [PR.swd_request(apndp, 0, addr23)] + data)
    return rx[0] >> 5


@cocotb.test()
async def swd_idcode_ctrlstat_wait_fault_parity(dut):
    c = Chip(dut)
    await c.start()
    tgt = SwdTarget(0x2BA01477)
    env = Env(c, tgt)
    await c.load(0, P.swd_out(H), chain=False)
    await stream(c, P.swd_out(H), [0xFF] * 7 + [0x00])           # line reset (56 ones) + idle
    assert tgt.line_resets == 1 and tgt.state == "ready", (tgt.line_resets, tgt.state)
    ack, val, par = await swd_read(c, 0, 0)                       # DPIDR
    assert ack == 1 and val == 0x2BA01477 and par == PR.parity32(val), (ack, hex(val), par)
    ack = await swd_write(c, 0, 1, 0x50000000)                    # CTRL/STAT: power-up requests
    assert ack == 1 and tgt.ctrl == 0x50000000, (ack, hex(tgt.ctrl))
    ack, val, par = await swd_read(c, 0, 1)
    assert ack == 1 and val == 0x50000000 and par == PR.parity32(val)
    ack = await swd_write(c, 0, 2, 0x000000F0)                    # SELECT
    assert ack == 1 and tgt.select == 0xF0
    # bad data parity must be rejected by the target (and flagged), value not stored
    ack = await swd_write(c, 0, 1, 0xDEADBEEF, bad_parity=True)
    assert ack == 1 and tgt.ctrl == 0x50000000 and "write data parity error" in tgt.errors
    tgt.errors.clear()
    # WAIT then OK: the host sees ACK=WAIT (no data phase) and can retry
    tgt.ack_script = [SwdTarget.WAIT, SwdTarget.OK]
    ack, _, _ = await swd_read(c, 0, 0)
    assert ack == SwdTarget.WAIT, f"expected WAIT, got {ack:#b}"
    await stream(c, P.swd_out(H), [0xFF] * 7 + [0x00])           # recover with a line reset
    ack, val, _ = await swd_read(c, 0, 0)
    assert ack == SwdTarget.OK and val == 0x2BA01477
    # FAULT
    tgt.ack_script = [SwdTarget.FAULT]
    ack, _, _ = await swd_read(c, 0, 0)
    assert ack == SwdTarget.FAULT
    assert not tgt.errors, tgt.errors
    dut._log.info("SWD host: line reset, DPIDR 0x2BA01477, CTRL/STAT write+readback, SELECT write, "
                  "data-parity rejection, WAIT and FAULT acknowledgements OK")
