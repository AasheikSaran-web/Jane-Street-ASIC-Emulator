"""CRC engine + stretch protocols (USB-LS, 10BASE-T) + protocols the chip was
never specifically designed for (PS/2, NoC-link valid/ready)."""
import random
import zlib

import cocotb

import programs as P
import protocols as PR
from chiplib import *
from protocol_models import (ManchesterDecoder, NocConsumer, Ps2Host, UsbLsDecoder,
                             crc16_usb, crc32_ref)


# ---------------------------------------------------------------- CRC block
_REFLECTED = {0xEDB88320: (32, 0x04C11DB7), 0xA001: (16, 0x8005), 0x8C: (8, 0x31)}   # reflected poly -> (width, normal poly)


async def load_table(c, poly):
    """configure the general CRC engine as a reflected CRC of the given (reflected) polynomial"""
    w, p = _REFLECTED[poly]
    await crc_configure(c, w, p, refin=True, refout=True)


async def hw_crc(c, data, seed):
    await c.write(0x0D0, seed)
    for b in data:
        await c.write(0x0D1, b)
    while (await c.read(0x0D2)) & 1:
        pass
    return await c.read(0x0D0)


@cocotb.test()
async def crc_programmable_polynomial(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(5)
    await load_table(c, 0xEDB88320)                      # CRC-32 (Ethernet)
    for n in (0, 1, 9, 60):
        d = [rng.getrandbits(8) for _ in range(n)]
        got = (await hw_crc(c, d, 0xFFFFFFFF)) ^ 0xFFFFFFFF
        assert got == zlib.crc32(bytes(d)) & 0xFFFFFFFF, f"crc32 n={n}: {got:#x}"
    # standard check value
    got = (await hw_crc(c, list(b"123456789"), 0xFFFFFFFF)) ^ 0xFFFFFFFF
    assert got == 0xCBF43926, hex(got)
    await load_table(c, 0xA001)                          # CRC-16 (USB): same hardware, new table
    got = (await hw_crc(c, list(b"123456789"), 0xFFFF)) ^ 0xFFFF
    assert got == 0xB4C8, hex(got)
    for n in (1, 8, 33):
        d = [rng.getrandbits(8) for _ in range(n)]
        assert ((await hw_crc(c, d, 0xFFFF)) ^ 0xFFFF) == crc16_usb(d)
    await load_table(c, 0x8C)                            # CRC-8/MAXIM, reflected
    got = await hw_crc(c, list(b"123456789"), 0x00)
    assert got & 0xFF == 0xA1, hex(got)
    dut._log.info("CRC LUT block: CRC-32 / CRC-16-USB / CRC-8-MAXIM from one engine, vs standard check values")


# ------------------------------------------------------------------- USB-LS
def crc5_bits_ok(bits16):
    reg = 0x1F
    for b in bits16:
        fb = ((reg >> 4) & 1) ^ b
        reg = (reg << 1) & 0x1F
        if fb:
            reg ^= 0x05
    return reg == 0x0C          # USB token residue


def token_raw(pid4, addr, endp):
    bits11 = [(addr >> i) & 1 for i in range(7)] + [(endp >> i) & 1 for i in range(4)]
    reg = 0x1F
    for b in bits11:
        fb = ((reg >> 4) & 1) ^ b
        reg = (reg << 1) & 0x1F
        if fb:
            reg ^= 0x05
    crc = reg ^ 0x1F
    crcbits = [(crc >> i) & 1 for i in (4, 3, 2, 1, 0)]         # MSB first on the wire
    return PR.bits_lsb([0x80, PR.usb_pid_byte(pid4)]) + bits11 + crcbits


async def usb_send(c, raw_bits, bit=40):
    levels = PR.usb_nrzi(PR.usb_stuff(raw_bits))
    levels = [0] * ((-len(levels)) % 8) + levels            # front-pad with idle J
    full, r, _ = PR.pack_lsb(levels)
    assert r == 0
    await c.load(0, P.usb_ls_packet(bit))
    dec = UsbLsDecoder(bit)
    c.observers.append(lambda ch: dec.feed(ch.uio(0), ch.uio(1)))
    rest = list(full)
    for b in rest[:4]:
        await c.push(0, b)
    rest = rest[4:]
    await c.start_lane(0)
    while rest:
        st = await c.status(0)
        if status_txcount(st) < 3:
            await c.push(0, rest.pop(0))
    await c.wait_done(0, gap=30)
    await c.idle(3 * bit + 30)
    c.observers.clear()
    return dec


@cocotb.test()
async def usb_low_speed_tx(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(11)
    await load_table(c, 0xA001)
    results = []
    # tokens
    for pid, name, addr, endp in [(0xD, "SETUP", 0x15, 0xA), (0x9, "IN", 0x7F, 0x0), (0x1, "OUT", 0x01, 0xF)]:
        dec = await usb_send(c, token_raw(pid, addr, endp))
        assert not dec.errors, dec.errors
        pkt = dec.packets[0]
        by = pkt["bytes"]
        assert by[0] == 0x80 and by[1] == PR.usb_pid_byte(pid) and pkt["nbits"] == 32, (by, pkt["nbits"])
        bits = PR.bits_lsb(by[2:4])
        assert crc5_bits_ok(bits), f"{name}: CRC5 residue wrong"
        assert sum(b << i for i, b in enumerate(bits[:7])) == addr
        assert sum(b << i for i, b in enumerate(bits[7:11])) == endp
        results.append(name)
    # handshake
    dec = await usb_send(c, PR.bits_lsb([0x80, PR.usb_pid_byte(0x2)]))
    assert dec.packets[0]["bytes"] == [0x80, 0xD2] and not dec.errors
    results.append("ACK")
    # data packets, CRC16 computed by the CHIP's CRC engine, incl. bit-stuffing stress
    for pid, payload in [(0x3, [0x12, 0x34, 0xFF, 0xFF, 0xFF, 0x00, 0xA5, 0x5A]),
                         (0xB, []), (0x3, [0xFF] * 8), (0x3, [rng.getrandbits(8) for _ in range(8)])]:
        crc = (await hw_crc(c, payload, 0xFFFF)) ^ 0xFFFF
        assert crc == crc16_usb(payload)
        raw = PR.bits_lsb([0x80, PR.usb_pid_byte(pid)] + payload + [crc & 0xFF, crc >> 8])
        dec = await usb_send(c, raw)
        assert not dec.errors, dec.errors
        by = dec.packets[0]["bytes"]
        assert by[2:2 + len(payload)] == payload, f"payload {by}"
        # residue check: CRC16 over data+crc (reflected, no final xor) == 0xB001
        reg = 0xFFFF
        for b in by[2:]:
            reg ^= b
            for _ in range(8):
                reg = (reg >> 1) ^ 0xA001 if reg & 1 else reg >> 1
        assert reg == 0xB001, f"CRC16 residue {reg:#x}"
        results.append(f"DATA{len(payload)}")
    dut._log.info(f"USB low-speed TX @1.5Mb/s (40 clk/bit): {results} - SYNC, PID, NRZI, bit stuffing, CRC5/CRC16 (HW LUT), EOP, exact bit grid")


# ------------------------------------------------------------------ Ethernet
@cocotb.test()
async def ethernet_10baset_manchester_tx(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(21)
    await load_table(c, 0xEDB88320)
    dst, src = [0x02, 0x11, 0x22, 0x33, 0x44, 0x55], [0x02, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE]
    payload = [rng.getrandbits(8) for _ in range(46)]
    body = dst + src + [0x08, 0x00] + payload
    fcs = (await hw_crc(c, body, 0xFFFFFFFF)) ^ 0xFFFFFFFF          # FCS from the chip's CRC engine
    assert fcs == zlib.crc32(bytes(body)) & 0xFFFFFFFF
    frame = [0x55] * 7 + [0xD5] + body + [fcs & 0xFF, fcs >> 8 & 0xFF, fcs >> 16 & 0xFF, fcs >> 24 & 0xFF]
    hb = PR.manchester_halfbits(frame)
    lane_bytes, r, _ = PR.pack_lsb(hb)
    assert r == 0 and len(lane_bytes) == 144
    H = 3                                                           # 50 ns half-bit at 60 MHz => 10 Mb/s
    await c.load(0, P.manchester_tx(H))
    dec = ManchesterDecoder(H)
    c.observers.append(lambda ch: dec.feed(ch.uio(0)))
    for b in lane_bytes[:4]:
        await c.push(0, b)
    rest = lane_bytes[4:]
    await c.start_lane(0)
    while rest:                                    # blind pacing: one lane byte every 8*H clocks
        await c.push(0, rest.pop(0))
        await c.idle(8 * H - 15)
    await c.wait_done(0, gap=10)
    await c.idle(60)
    c.observers.clear()
    assert not dec.errors, dec.errors[:3]
    got = dec.frames[0]["bytes"]
    assert got == frame, "decoded frame differs"
    assert zlib.crc32(bytes(got[8:-4])) & 0xFFFFFFFF == int.from_bytes(bytes(got[-4:]), "little")
    dut._log.info("10BASE-T Manchester TX: 72-byte frame (preamble, SFD, MAC hdr, FCS from HW CRC-32) at 10 Mb/s, "
                  "every bit has its mid-cell transition, exact half-bit grid")


# ------------------------------------------------------------- PS/2 + NoC
@cocotb.test()
async def ps2_device_tx_unsupported_protocol(dut):
    """A protocol nothing in the chip was designed for: only a new table."""
    c = Chip(dut)
    await c.start()
    rng = random.Random(31)
    data = [rng.getrandbits(8) for _ in range(4)]
    await c.load(0, P.ps2_tx(1200))            # tick = 20 us -> 80 us clock period
    host = Ps2Host()
    c.observers.append(lambda ch: host.feed(ch.uio(1), ch.uio(0)))
    for b in data:
        await c.push(0, b)
    await c.start_lane(0)
    await c.wait_done(0, gap=2000)
    await c.idle(500)
    c.observers.clear()
    assert host.frames == data, f"{host.frames} != {data}"
    assert not host.errors, host.errors[:3]
    dut._log.info("PS/2 device->host (odd parity via the parity slot, open-drain clk/data): 4 frames OK, "
                  "clock 30-50us, data stable around the falling edge")


@cocotb.test()
async def noc_link_valid_ready_handshake(dut):
    c = Chip(dut)
    await c.start()
    for maxd, seed in ((12, 41), (0, 42)):
        rng = random.Random(seed)
        cons = NocConsumer(rng, maxd)
        await c.load(2, P.noc_link_tx())        # lane2: VALID uo5, DATA uo6, READY <- ui5

        def obs(ch):
            uo = ch.uo_out
            ready = cons.feed((uo >> 5) & 1, (uo >> 6) & 1)
            ch.set_ui_hi(0, ready)

        c.observers.append(obs)
        data = [rng.getrandbits(8) for _ in range(4)]
        for b in data:
            await c.push(2, b)
        await c.start_lane(2)
        await c.wait_done(2, gap=20)
        await c.idle(60)
        c.observers.remove(obs)
        assert not cons.violations, cons.violations[:3]
        flits = [sum(cons.bits[i + k] << k for k in range(8)) for i in range(0, len(cons.bits), 8)]
        assert flits == data, f"{flits} != {data}"
        dut._log.info(f"NoC link 4-phase valid/ready (consumer latency 0..{maxd}): 4 flits x 8 bits, no protocol violations")
