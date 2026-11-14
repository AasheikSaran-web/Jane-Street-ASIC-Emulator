"""Later additions: 9-bit UART, SWD JTAG-to-SWD switch, CAN extended IDs
(incl. std-vs-ext arbitration), CAN listen-only receive."""
import random

import cocotb
from cocotb.triggers import RisingEdge

import programs as P
import protocols as PR
from chiplib import *
from protocol_models import CanNode, SwdTarget, UartMonitor, uart_levels
from test_can import LB, N, can_send
from test_swd import Env, stream, swd_read, H as SWDH


# ------------------------------------------------------------ UART 9-bit
@cocotb.test()
async def uart_9bit_tx_and_rx(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(91)
    div = 16
    vals = [rng.getrandbits(9) for _ in range(6)] + [0x1FF, 0x100, 0x0FF, 0x000]
    await c.load(0, P.uart_tx9(div))
    mon = UartMonitor(div, 9, None, 1)
    c.observers.append(lambda ch: mon.feed(ch.uio(0)))
    pairs = [x for v in vals for x in (v & 0xFF, v >> 8)]
    for b in pairs[:4]:
        await c.push(0, b)
    rest = pairs[4:]
    await c.start_lane(0)
    while rest:
        st = await c.status(0)
        if status_txcount(st) < 3:
            await c.push(0, rest.pop(0))
    await c.wait_done(0)
    await c.idle(5 * div)
    c.observers.clear()
    assert [f["byte"] for f in mon.frames] == vals, f"{[f['byte'] for f in mon.frames]} != {vals}"
    assert all(f["stop_ok"] for f in mon.frames) and not mon.timing_errors
    # RX
    hd = 8
    rvals = [rng.getrandbits(9) for _ in range(5)] + [0x1FF, 0x100]
    lv = uart_levels(rvals, 2 * hd, nbits=9, gap_bits=1)
    await c.load(0, P.uart_rx9(hd))
    await c.start_lane(0)
    it = iter(lv)
    c.observers.append(lambda ch: ch.ext_drive(0, next(it, None)))
    got = []
    for _ in range(len(lv) // 20 + 40):
        await c.idle(20)
        st = await c.status(0)
        for _ in range(status_rxcount(st)):
            got.append(await c.pop(0))
    c.observers.clear()
    c.ext_drive(0, None)
    st = await c.status(0)
    got += [await c.pop(0) for _ in range(status_rxcount(st))]
    dec = [got[i] | (((got[i + 1] >> 7) & 1) << 8) for i in range(0, len(got) - 1, 2)]
    assert dec == rvals, f"{dec} != {rvals}"
    dut._log.info("UART 9-bit: TX 10 frames (incl. 0x1FF/0x100) on the exact bit grid; RX of 7 frames, ninth bit recovered")


# ---------------------------------------------- SWD JTAG-to-SWD switch
@cocotb.test()
async def swd_jtag_to_swd_switch_sequence(dut):
    c = Chip(dut)
    await c.start()
    tgt = SwdTarget(0x2BA01477, require_switch=True)
    Env(c, tgt)
    await c.load(0, P.swd_out(SWDH), chain=False)
    # a plain line reset is NOT enough for a dual-protocol target
    await stream(c, P.swd_out(SWDH), [0xFF] * 7 + [0x00])
    ack, val, _ = await swd_read(c, 0, 0)
    assert ack != SwdTarget.OK and not tgt.log, f"target answered before the switch sequence (ack={ack:#b})"
    # line reset, 0xE79E, line reset, idle
    await stream(c, P.swd_out(SWDH), [0xFF] * 7 + [0x9E, 0xE7] + [0xFF] * 7 + [0x00])
    assert tgt.switched
    ack, val, par = await swd_read(c, 0, 0)
    assert ack == SwdTarget.OK and val == 0x2BA01477, (ack, hex(val))
    dut._log.info("SWD: dual-protocol target stays silent after a bare line reset, answers DPIDR after reset + 0xE79E + reset")


# ------------------------------------------------- CAN extended + arbitration
@cocotb.test()
async def can_extended_ids_and_std_vs_ext_arbitration(dut):
    c = Chip(dut)
    await c.start()
    ident, data = 0x1ABCDEF0, [1, 2, 3, 4, 5, 6, 7, 8]
    dec, node, st, rx, left, stuffed, pad = await can_send(c, ident, data, ext=True)
    f = dec.frames[0]
    assert f["ext"] and f["id"] == ident and f["data"] == data and f["crc_ok"] and f["acked"], f
    await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR)
    # chip STD 0x123 vs node EXT with the same 11-bit base id: the standard frame wins (RTR 0 < SRR 1)
    nbits = PR.can_stuff(PR.can_frame_bits((0x123 << 18) | 0x1555, [0xAA], ext=True)) + [1, 1, 1] + [1] * 10
    node = CanNode(N, frame=nbits, arb_bits=33)
    cs = PR.can_tx_stream(0x123, [0x77, 0x88])[1]
    node.ack_bit = len(cs) + 1
    dec, node, st, rx, left, stuffed, pad = await can_send(c, 0x123, [0x77, 0x88], node=node)
    assert node.lost, "extended frame must lose to a standard frame with the same base id"
    f = dec.frames[0]
    assert f["id"] == 0x123 and not f["ext"] and f["data"] == [0x77, 0x88] and f["crc_ok"], f
    await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR | CTRL_ABORT)
    # chip EXT vs node STD (same base id): the chip must LOSE
    nbits = PR.can_stuff(PR.can_frame_bits(0x123, [0x5A])) + [1, 1, 1] + [1] * 10
    node = CanNode(N, frame=nbits, arb_bits=33)
    dec, node, st, rx, left, stuffed, pad = await can_send(c, (0x123 << 18) | 0x2AAAA, [0x11], node=node, ext=True)
    assert status_pc(st) == LB["err"], f"extended chip frame must lose to the standard one (pc={status_pc(st)})"
    f = dec.frames[0]
    assert f["id"] == 0x123 and not f["ext"] and f["data"] == [0x5A] and f["crc_ok"], f
    dut._log.info("CAN extended 29-bit TX (CRC15, stuffing, ACK); std vs ext arbitration decided correctly both ways")


# ------------------------------------------------------ CAN listen-only RX
@cocotb.test()
async def can_listen_only_receive(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(95)
    frames = [(0x123, [0xDE, 0xAD], False), (0x1ABCDEF0, [rng.getrandbits(8) for _ in range(8)], True),
              (0x7FF, [0xFF] * 8, False), (0x000, [0x00] * 8, False), (0x555, [], False)]
    for ident, data, ext in frames:
        bits = PR.can_stuff(PR.can_frame_bits(ident, data, ext=ext)) + [1, 1, 1] + [1] * 7
        levels = [1] * 300
        for b in bits:
            levels += [b] * N
        levels += [1] * 400
        await c.load(0, P.can_rx_listen(N), chain=False)
        await c.start_lane(0)
        it = iter(levels)
        c.observers.append(lambda ch: ch.ext_drive(1, next(it, 1)))
        need = (len(bits) - 10) // 8 + 1
        got = []
        for _ in range(len(levels) // 25 + 20):
            await c.idle(25)
            st = await c.status(0)
            for _ in range(status_rxcount(st)):
                got.append(await c.pop(0))
            if len(got) >= need:
                break
        c.observers.clear()
        c.ext_drive(1, None)
        await c.lane_write(0, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        raw = [(b >> i) & 1 for b in got for i in range(8)]
        r = PR.can_decode_raw(raw)
        assert r and r["crc_ok"] and r["id"] == ident and r["ext"] == ext and r["data"] == data, (r, got)
    dut._log.info("CAN listen-only RX: 5 frames (std/ext, 0-8 bytes, worst-case stuffing) captured at the sample point "
                  "and decoded in software with CRC-15")
