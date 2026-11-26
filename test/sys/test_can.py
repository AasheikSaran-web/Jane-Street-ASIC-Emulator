"""CAN: transmit with ACK, arbitration (win and lose), bit-error detection."""
import random

import cocotb

import programs as P
import uasm
import protocols as PR
from chiplib import *
from protocol_models import CanDecoder, CanNode

N = 60      # 1 Mbit/s at 60 MHz
LB = uasm.assemble(P.can_tx(N)).labels


async def can_send(c, ident, data, node=None, ack=True, force_bit=None, ext=False, trace=None):
    """Chip transmits (lane0: TX uio0, RX uio1).  The bus = chip TX AND node TX."""
    fifo, stuffed = PR.can_tx_stream(ident, data, ext=ext)
    await c.load(0, P.can_tx(N), chain=False)
    dec = CanDecoder(N)
    if node is None:
        node = CanNode(N, ack_bit=(len(stuffed) + 1) if ack else None, force_bit=force_bit)
    pad = (-len(stuffed)) % 8

    def obs(ch):
        oe = int(ch.dut.uio_oe.value) & 1
        chip_tx = (int(ch.dut.uio_out.value) & 1) if oe else 1
        bus = chip_tx & node.tx
        node.tick(bus)
        bus = chip_tx & node.tx
        dec.feed(bus)
        if trace is not None:
            trace.append(bus)
        ch.ext_drive(1, bus)               # RX pin: what the transceiver reports

    c.observers.append(obs)
    rest = list(fifo)
    for b in rest[:4]:
        await c.push(0, b)
    rest = rest[4:]
    await c.start_lane(0)
    while rest and True:
        st = await c.status(0)
        if not (st & ST_BUSY):
            break
        if status_txcount(st) < 3:
            await c.push(0, rest.pop(0))
    st = await c.wait_done(0, gap=40)
    await c.idle((len(node.frame or []) + 15) * N)      # let the other node finish its frame
    c.observers.remove(obs)
    c.ext_drive(1, None)
    rx = [await c.pop(0) for _ in range(status_rxcount(st))]
    return dec, node, st, rx, len(rest), stuffed, pad


@cocotb.test()
async def can_tx_acked_and_unacked(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(81)
    for ident, data in [(0x123, [0xDE, 0xAD, 0xBE, 0xEF]), (0x7FF, []), (0x000, [0xFF] * 8),
                        (0x555, [rng.getrandbits(8) for _ in range(8)])]:
        dec, node, st, rx, left, stuffed, pad = await can_send(c, ident, data)
        assert not dec.errors, dec.errors
        f = dec.frames[0]
        assert f["id"] == ident and f["data"] == data and f["crc_ok"], f
        assert f["delim_ok"] and f["eof_ok"] and f["acked"], f
        assert rx and (rx[0] >> 1) & 1 == 0, f"ACK slot must read dominant in the lane's RX byte: {rx}"
        await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR)
    # no receiver acknowledges: the lane must SEE the recessive ACK slot
    dec, node, st, rx, left, stuffed, pad = await can_send(c, 0x321, [1, 2, 3], ack=False)
    assert dec.frames[0]["id"] == 0x321 and not dec.frames[0]["acked"]
    assert rx and (rx[0] >> 1) & 1 == 1, f"missing ACK must be visible to the host: {rx}"
    dut._log.info("CAN TX @1 Mb/s: 4 frames (IDs 0x123/0x7FF/0x000/0x555, 0-8 bytes) decoded with CRC15, bit stuffing, ACK seen; missing ACK also visible")


@cocotb.test()
async def can_arbitration_win_lose_and_bit_error(dut):
    c = Chip(dut)
    await c.start()
    # ---- chip (0x123) vs node (0x100): the NODE has the lower ID and wins
    nf, _ = PR.can_tx_stream(0x100, [0xA1, 0xB2])
    node_bits = PR.can_stuff(PR.can_frame_bits(0x100, [0xA1, 0xB2])) + [1, 0, 1] + [1] * 10   # delim, ack(slot rec), delim, eof
    node = CanNode(N, frame=node_bits)
    dec, node, st, rx, left, stuffed, pad = await can_send(c, 0x123, [0x11, 0x22, 0x33], node=node)
    assert not (st & ST_BUSY) and status_pc(st) == LB["err"], f"chip must halt at err (pc={status_pc(st)})"
    assert node.lost is False
    f = dec.frames[0]
    assert f["id"] == 0x100 and f["data"] == [0xA1, 0xB2] and f["crc_ok"], f
    assert c.uio(0) == 1, "after losing arbitration the TX pin must be recessive"
    await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR | CTRL_ABORT)
    # ---- chip (0x100) vs node (0x123): the CHIP wins, the node backs off
    node_bits = PR.can_stuff(PR.can_frame_bits(0x123, [0x55])) + [1, 1, 1] + [1] * 10
    node = CanNode(N, frame=node_bits, ack_bit=None)
    cf, cs = PR.can_tx_stream(0x100, [0xC0, 0xFF, 0xEE])
    node.ack_bit = len(cs) + 1
    dec, node, st, rx, left, stuffed, pad = await can_send(c, 0x100, [0xC0, 0xFF, 0xEE], node=node)
    assert node.lost, "node with the higher ID must lose arbitration"
    f = dec.frames[0]
    assert f["id"] == 0x100 and f["data"] == [0xC0, 0xFF, 0xEE] and f["crc_ok"] and f["acked"], f
    assert status_pc(st) == LB["end"], f"winning chip must finish normally (pc={status_pc(st)})"
    await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR | CTRL_ABORT)
    # ---- bit error: another node forces a dominant bit while the chip sends a recessive data bit
    fifo, stuffed = PR.can_tx_stream(0x1AA, [0xFF, 0xFF, 0xFF])
    k = next(i for i in range(40, len(stuffed)) if stuffed[i] == 1)       # a recessive bit inside the data field
    dec, node, st, rx, left, stuffed, pad = await can_send(c, 0x1AA, [0xFF, 0xFF, 0xFF], force_bit=k)
    assert status_pc(st) == LB["err"] and not (st & ST_BUSY), f"bit error must halt at err (pc={status_pc(st)})"
    dut._log.info(f"CAN: lost arbitration (0x123 vs 0x100) -> err halt + TX released, bus frame 0x100 intact; "
                  f"won arbitration (0x100 vs 0x123) -> node backs off, frame acked; bit error at stuffed bit {k} detected")
