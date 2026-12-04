"""Chip output decoded by the third-party sigrok protocol decoders (libsigrokdecode via pysigrok, GPL, pip-installed
only): an independent decoder of what the chip drove on the pads."""
import random

import cocotb
import crccheck.crc as crccheck

import programs as P
import protocols as PR
import sigrok_run as SR
from chiplib import *
from protocol_models import I2cSlave, OneWireSlave, Ps2Host, SwdTarget
from test_swd import H, Env, stream, swd_read, swd_write
from test_wide import setup, xrun
import programs_h as PH
from test_can import can_send
from third_party.canframe import CANFrame
from test_extra import hw_crc, load_table, token_raw, usb_send
import programs_x as X

FS = 60e6                # the chip's 60 MHz clock: one sample per clock
PERIOD_NS = 16.666       # 60.002 MHz (1 ps simulator resolution)


class Rec:
    """records the resolved pad vector (uio bit n = sample bit n) every clock"""

    def __init__(self, c):
        self.s = []
        c.observers.append(lambda ch: self.s.append(ch.uio_in))

    def ann(self, rows, cls):
        return [(a, e, t) for a, e, k, t in rows if k == cls]


class RecUsb:
    """low-speed bus as the host's pull-ups/downs make it: released D+ reads 0 (15k pulldown), released D- reads 1"""

    def __init__(self, c):
        self.s = []
        c.observers.append(self.feed)

    def feed(self, ch):
        oe, out = int(ch.dut.uio_oe.value), int(ch.dut.uio_out.value)
        dp = (out & 1) if oe & 1 else 0
        dm = (out >> 1 & 1) if oe & 2 else 1
        self.s.append(dp | dm << 1)


@cocotb.test()
async def swd_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    tgt = SwdTarget(0x2BA01477)
    Env(c, tgt)
    rec = Rec(c)
    await c.load(0, P.swd_out(H), chain=False)
    await stream(c, P.swd_out(H), [0xFF] * 7 + [0x00])
    await swd_read(c, 0, 0)
    await swd_write(c, 0, 1, 0x50000000)
    await swd_read(c, 0, 1)
    rows = SR.decode(rec.s, "swd", {"swclk": 0, "swdio": 1}, FS)
    seq = [(k, t[0]) for _, _, k, t in rows]
    assert seq[0] == ("reset", "LINERESET"), seq[:3]
    assert ("read", "IDCODE") in seq and ("write", "W CTRL/STAT") in seq and ("read", "R CTRL/STAT") in seq, seq
    assert [t for k, t in seq if k == "ack"] == ["OK"] * 3, seq
    assert [t for k, t in seq if k == "data"] == ["0x2ba01477", "0x50000000", "0x50000000"], seq
    dut._log.info("chip SWD host decoded by the sigrok swd decoder: LINERESET, IDCODE read 0x2ba01477, "
                  "CTRL/STAT write+read 0x50000000, all ACK=OK")


@cocotb.test()
async def swd_wait_fault_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    tgt = SwdTarget(0x2BA01477)
    Env(c, tgt)
    rec = Rec(c)
    await c.load(0, P.swd_out(H), chain=False)
    await stream(c, P.swd_out(H), [0xFF] * 7 + [0x00])
    tgt.ack_script = [SwdTarget.WAIT, SwdTarget.FAULT]
    await swd_read(c, 0, 0)
    await stream(c, P.swd_out(H), [0xFF] * 7 + [0x00])
    await swd_read(c, 0, 0)
    rows = SR.decode(rec.s, "swd", {"swclk": 0, "swdio": 1}, FS)
    acks = [t[0] for _, _, k, t in rows if k == "ack"]
    assert acks == ["WAIT", "FAULT"], acks
    dut._log.info("chip SWD: WAIT and FAULT acknowledgements decoded identically by the sigrok swd decoder")


def dump(dut, rows, n=60):
    dut._log.info("classes: %s" % sorted({k for _, _, k, _ in rows}))
    for r in rows[:n]:
        dut._log.info(f"   {r}")


@cocotb.test()
async def onewire_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    rom7 = [0x28, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66]
    dev = OneWireSlave(rom7)
    c.observers.append(lambda ch: ch.ext_drive(0, 0 if dev.tick(ch.uio(0)) else None))
    rec = Rec(c)
    await c.load(0, P.onewire_reset(), chain=False)
    await c.start_lane(0)
    await c.wait_done(0, gap=200)
    await c.pop(0)
    await c.load(0, P.onewire_write(), chain=True)
    await c.push(0, 0x33)
    await c.start_lane(0)
    await c.wait_done(0, gap=100)
    for _ in range(2):
        await c.load(0, P.onewire_read(), chain=True)
        for _ in range(4):
            await c.push(0, 0)
        await c.start_lane(0)
        await c.wait_done(0, gap=100)
        st = await c.status(0)
        [await c.pop(0) for _ in range(status_rxcount(st))]
    link = SR.decode(rec.s, "onewire_link", {"owr": 0}, FS)
    assert [t[0] for _, _, k, t in link if k == "presence"] == ["Presence: true"], link[:3]
    assert not [r for r in link if r[2] == "warning"], [r for r in link if r[2] == "warning"][:3]
    net = [t[0] for _, _, _, t in SR.decode(rec.s, "onewire_link", {"owr": 0}, FS, stack=[("onewire_network", {})])]
    rom = rom7 + [crccheck.Crc8Maxim.calc(bytes(rom7))]
    want = int.from_bytes(bytes(rom), "little")
    assert net == ["Reset/presence: true", "ROM command: 0x33 'Read ROM'", f"ROM: {want:#018x}"], net
    dut._log.info(f"chip 1-Wire master decoded by sigrok onewire_link/onewire_network: reset+presence, Read ROM 0x33, "
                  f"ROM {bytes(rom).hex()} (CRC byte {rom[7]:#04x} == crccheck CRC-8/MAXIM); every slot >= 60 us")


@cocotb.test()
async def ps2_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    rng = random.Random(31)
    data = [rng.getrandbits(8) for _ in range(4)]
    await c.load(0, P.ps2_tx(1200))
    rec = Rec(c)
    for b in data:
        await c.push(0, b)
    await c.start_lane(0)
    await c.wait_done(0, gap=2000)
    await c.idle(500)
    rows = SR.decode(rec.s, "ps2", {"clk": 1, "data": 0}, FS)
    words = [int(tx[0].split(": ")[1], 16) for _, _, k, tx in rows if k == "word"]
    assert words == data, f"sigrok ps2 decoded {words}, chip sent {data}"
    assert sum(k == "parity-ok" for _, _, k, _ in rows) == 4 and sum(k == "stop-bit" for _, _, k, _ in rows) == 4
    assert not [r for r in rows if "parity-err" in r[2] or "warning" in r[2]]
    dut._log.info(f"chip PS/2 device TX decoded by the sigrok ps2 decoder: {[hex(w) for w in words]}, odd parity OK, stop bits OK")


@cocotb.test()
async def i2s_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    await setup(c)
    rng = random.Random(131)
    Hh = 12
    samples = [rng.getrandbits(16) for _ in range(6)] + [0x0000, 0xFFFF, 0x8000, 0x7FFF]
    fifo = [b for v in samples for b in (v >> 8, v & 0xFF)]
    await c.load_x(X.i2s_tx(Hh))
    rec = Rec(c)
    await xrun(c, tx=fifo)
    await c.idle(8 * Hh)
    rows = SR.decode(rec.s, "i2s", {"sck": 0, "ws": 1, "sd": 2}, FS)
    got = [(k, int(tx[0].split(": ")[1], 16)) for _, _, k, tx in rows]
    assert [v for _, v in got[:len(samples)]] == samples, f"sigrok i2s {[hex(v) for _, v in got]}"
    assert [k for k, _ in got[:len(samples)]] == ["left", "right"] * (len(samples) // 2)
    dut._log.info(f"chip I2S master TX decoded by the sigrok i2s decoder: {len(samples)} 16-bit stereo words identical, L/R alternate")


@cocotb.test()
async def ws2812_and_dmx512_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    leds = [0x112233, 0xFF0000, 0x00FF00, 0x0000FF, 0xA5A5A5]
    data = [b for w in leds for b in (w >> 16 & 255, w >> 8 & 255, w & 255)]
    await c.load(0, PH.ws2812())
    rec = Rec(c)
    for b in data[:4]:
        await c.push(0, b)
    rest = data[4:]
    await c.start_lane(0)
    while rest:
        st = await c.status(0)
        if status_txcount(st) < 3:
            await c.push(0, rest.pop(0))
    await c.wait_done(0, gap=60)
    await c.idle(3500)
    rows = SR.decode(rec.s, "rgb_led_ws281x", {"din": 0}, FS)
    rgb = [t[0] for _, _, k, t in rows if k == "rgb"]
    dut._log.info(f"sigrok rgb annotations: {rgb}")
    want = ["#%02x%02x%02x" % (w >> 8 & 255, w >> 16, w & 255) for w in leds]        # GRB words -> sigrok #RRGGBB
    assert rgb == want, f"sigrok {rgb} != {want}"
    # DMX512: BREAK + MAB + start code + 4 slots at 250 kbaud 8N2
    DIV = 240
    slots = [0x00, 0x7F, 0x00, 0xFF, 0x55]
    rec2 = Rec(c)
    await c.load(0, P.uart_break(DIV, 25), chain=False)
    await c.start_lane(0)
    await c.wait_done(0)
    await c.load(0, P.uart_tx(DIV, 8, None, 2), chain=True)
    for b in slots[:4]:
        await c.push(0, b)
    await c.start_lane(0)
    await c.push(0, slots[4])
    await c.wait_done(0, gap=40)
    await c.idle(3 * DIV)
    rows = SR.decode(rec2.s, "uart", {"rx": 0}, FS, {"baudrate": 250000, "stop_bits": 2.0}, stack=[("dmx512", {})])
    brk = [(e - s) / 60 for s, e, k, _ in rows if k == "break"]
    mab = [(e - s) / 60 for s, e, k, _ in rows if k == "mab"]
    assert brk and brk[0] >= 88 and mab and mab[0] >= 8, (brk, mab)
    assert [t[0] for _, _, k, t in rows if k == "startcode"] == ["STARTCODE 0"]
    assert [int(t[0].split(": ")[1]) for _, _, k, t in rows if k == "databyte"] == slots[1:], rows
    dut._log.info(f"chip DMX512 decoded by sigrok uart+dmx512: BREAK {brk[0]:.0f} us, MAB {mab[0]:.1f} us, start code 0, "
                  f"slots {slots[1:]}")


@cocotb.test()
async def can_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    rng = random.Random(81)
    n = 0
    for ident, data, ext in [(0x123, [0xDE, 0xAD, 0xBE, 0xEF], False), (0x100, [], False),
                             (0x1ABCDE12, [1, 2, 3], True), (0x555, [rng.getrandbits(8) for _ in range(8)], False),
                             (0x0, [0xFF] * 8, False)]:
        trace = []
        await can_send(c, ident, data, ext=ext, trace=trace)
        samples = [1] * 120 + trace + [1] * 120
        rows = SR.decode(samples, "can", {"can_rx": 0}, FS, {"nominal_bitrate": 1000000, "sample_point": 75.0})
        txt = lambda k: [t[0] for _, _, kk, t in rows if kk == k]
        assert not txt("warning"), txt("warning")
        if ext:
            assert txt("full-id") == [f"Full Identifier: {ident} ({ident:#x})"], txt("full-id")
        else:
            assert txt("id") == [f"Identifier: {ident} ({ident:#x})"], txt("id")
        assert txt("dlc") == [f"Data length code: {len(data)}"], txt("dlc")
        assert txt("data") == [f"Data byte {i}: {b:#04x}" for i, b in enumerate(data)], txt("data")
        assert txt("ack-slot") == ["ACK slot: ACK"] and txt("eof") == ["End of frame"], rows[-6:]
        ref = (CANFrame(id_a=ident >> 18, id_b=ident & 0x3FFFF, ide=True, data=bytes(data), ack=0) if ext
               else CANFrame(id_a=ident, data=bytes(data), ack=0))
        refcrc = int(ref.fields["crc"], 2)
        assert [int(x.split(": ")[1], 16) for x in txt("crc-sequence")] == [refcrc], (txt("crc-sequence"), hex(refcrc))
        await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR)
        n += 1
    dut._log.info(f"chip CAN TX decoded by the sigrok can decoder: {n} frames (std and 29-bit ext, 0-8 data bytes, "
                  "worst-case stuffing), ID/DLC/data identical, ACK slot dominant, EOF, no warnings, CRC-15 sequence equals Tindell's canframe.py")


@cocotb.test()
async def usb_tx_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    await load_table(c, 0xA001)
    rec = RecUsb(c)

    async def send(raw):
        await usb_send(c, raw)                      # (clears the observer list when it finishes)
        c.observers.append(rec.feed)

    sent = []
    for pid, a, e in [(0xD, 0x15, 0xA), (0x9, 0x7F, 0x0), (0x1, 0x01, 0xF)]:
        await send(token_raw(pid, a, e))
        sent.append(({0xD: "SETUP", 0x9: "IN", 0x1: "OUT"}[pid], a, e))
    await send(PR.bits_lsb([0x80, PR.usb_pid_byte(0x2)]))
    payload = [0x12, 0x34, 0xFF, 0xFF, 0xFF, 0x00, 0xA5, 0x5A]
    crc = (await hw_crc(c, payload, 0xFFFF)) ^ 0xFFFF
    await send(PR.bits_lsb([0x80, PR.usb_pid_byte(0x3)] + payload + [crc & 0xFF, crc >> 8]))
    await c.idle(200)
    rows = SR.decode(rec.s, "usb_signalling", {"dp": 0, "dm": 1}, FS, {"signalling": "low-speed"},
                     stack=[("usb_packet", {"signalling": "low-speed"})])
    txt = lambda k: [t[0] for _, _, kk, t in rows if kk == k]
    assert txt("packet-setup") == ["SETUP ADDR 21 EP 10"] and txt("packet-in") == ["IN ADDR 127 EP 0"], rows[:8]
    assert txt("packet-out") == ["OUT ADDR 1 EP 15"] and txt("packet-ack") == ["ACK"], rows
    assert txt("packet-data0") == ["DATA0 [ 12 34 FF FF FF 00 A5 5A ]"], txt("packet-data0")
    assert len(txt("crc5-ok")) == 3 and len(txt("crc16-ok")) == 1 and not txt("sync-err") and not txt("packet-invalid")
    crc16 = [int(x.split(": ")[1], 16) for x in txt("crc16-ok")]
    dut._log.info(f"chip USB low-speed TX decoded by sigrok usb_signalling+usb_packet: SETUP/IN/OUT tokens (CRC5 ok), ACK, "
                  f"DATA0 with 8 bytes (CRC16 ok; chip-computed {crc:#06x} on the wire), stuffing and EOP accepted")


@cocotb.test()
async def uart_parity_formats_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    rng = random.Random(61)
    div = 52
    for nbits, parity, stop in [(8, "even", 1), (8, "odd", 1), (7, "even", 2), (8, None, 2), (5, "odd", 1)]:
        data = [rng.getrandbits(nbits) for _ in range(4)]
        await c.load(0, P.uart_tx(div, nbits, parity, stop), chain=False)
        rec = Rec(c)
        for b in data:
            await c.push(0, b)
        await c.start_lane(0)
        await c.wait_done(0)
        await c.idle(3 * div)
        c.observers.pop()
        opts = {"baudrate": int(FS / div), "data_bits": nbits, "parity": parity or "none", "stop_bits": float(stop)}
        rows = SR.decode(rec.s, "uart", {"rx": 0}, FS, opts)
        words = [int(t[0], 16) for _, _, k, t in rows if k == "rx-data"]
        assert words == data, f"{nbits}{parity}{stop}: sigrok {words} vs {data}"
        bad = [r for r in rows if "warning" in r[2]]
        if bad:
            dump(dut, rows, 24)
        assert not bad, bad[:3]
        await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR)
        dut._log.info(f"chip UART TX {nbits}{(parity or 'N')[0].upper()}{stop} at {int(FS / div)} baud decoded by sigrok uart "
                      f"(parity checked): {words}, no warnings")


@cocotb.test()
async def i2c_decoded_by_sigrok(dut):
    c = Chip(dut)
    await c.start(PERIOD_NS)
    from test_i2c import Bus, first, run
    div = 8
    slave = I2cSlave(0x50, read_data=[0x11, 0x22, 0x33])
    bus = Bus(c, slave)
    rec = Rec(c)
    await first(c, P.i2c_start(div))
    await run(c, P.i2c_write_bytes(div), [0x50 << 1, 0x07])
    await run(c, P.i2c_start(div, repeated=True))
    await run(c, P.i2c_write_bytes(div), [(0x50 << 1) | 1])
    await run(c, P.i2c_read_bytes(div), [0, 0, 0])
    await run(c, P.i2c_stop(div))
    await c.idle(100)
    rows = SR.decode(rec.s, "i2c", {"scl": 1, "sda": 0}, FS, {"address_format": "unshifted"})
    seq = [t[0] for _, _, k, t in rows if k != "bit"]
    want = ["Start", "Write", "Address write: A0", "ACK", "Data write: 07", "ACK", "Start repeat", "Read", "Address read: A1",
            "ACK", "Data read: 11", "ACK", "Data read: 22", "ACK", "Data read: 33", "NACK", "Stop"]
    assert seq == want, seq
    bus.detach()
    dut._log.info("chip I2C master decoded by sigrok i2c: START, 0xA0 write ACK, data 07 ACK, repeated START, 0xA1 read ACK, "
                  "11 22 33 with the last byte NACKed, STOP")
