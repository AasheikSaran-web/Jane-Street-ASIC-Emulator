"""USB low-speed against the third-party valentyusb packet encoder (Luke Valenty, BSD-3, vendored unmodified
apart from nothing: tools/third_party/valentyusb).  It builds tokens/data/handshakes, CRC5/CRC16, NRZI and bit
stuffing independently of this project; the chip must receive them and must produce the same CRCs and levels."""
import random

import cocotb

import programs as P
import protocols as PR
from chiplib import *
from protocol_models import UsbLsDecoder
from test_extra import hw_crc, load_table
from test_linerx import J, K, SE0, capture, paced, setup_usb_like
from third_party.valentyusb.usbcore.pid import PID
from third_party.valentyusb.usbcore.utils import packet as VU


def to_bytes(bits):
    return [sum(int(bits[j + k]) << k for k in range(8)) for j in range(0, len(bits) - len(bits) % 8, 8)]


def symbols(wrapped):
    return [{"K": K, "J": J, "_": SE0}[ch] for ch in wrapped.upper()]


def packets(rng):
    out = []
    for pid, a, e in [(PID.SETUP, 0x15, 0xA), (PID.IN, 0x7F, 0x0), (PID.OUT, 0x01, 0xF), (PID.SETUP, 0, 0)]:
        out.append((f"token {pid.name} a{a} e{e}", VU.token_packet(pid, a, e)))
    out.append(("handshake ACK", VU.handshake_packet(PID.ACK)))
    out.append(("handshake NAK", VU.handshake_packet(PID.NAK)))
    for pid, payload in [(PID.DATA0, [0x12, 0x34, 0xFF, 0xFF, 0xFF, 0x00, 0xA5, 0x5A]), (PID.DATA1, [0xFF] * 8),
                         (PID.DATA0, [0x80, 0x06, 0x03, 0x03, 0x09, 0x04, 0x00, 0x02]),
                         (PID.DATA1, [rng.getrandbits(8) for _ in range(8)]), (PID.DATA1, [])]:
        out.append((f"data {pid.name} n{len(payload)}", VU.data_packet(pid, payload)))
    return out


@cocotb.test()
async def chip_rx_of_third_party_packets(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(31)
    await setup_usb_like(c)
    n = 0
    for err in (0.0, 0.02, -0.02):
        for name, bits in packets(rng):
            wrapped = VU.wrap_packet(bits, cycles=1)           # K/J line states, NRZI + stuffing + SYNC + EOP
            line = wrapped[:wrapped.index("_")]                # up to EOP
            drive = [J] * 120 + paced(symbols(wrapped), 40, err) + [J] * 200
            got, nbits, st = await capture(c, drive)
            assert (st >> 1) & 1 and not (st >> 4) & 1, f"{name}: status {st:#x}"
            assert nbits == len(line), f"{name} err={err}: chip counted {nbits} line bits, valentyusb has {len(line)}"
            # destuff the chip's captured bits (a zero after six ones) and compare with valentyusb's raw packet
            cb = [(b >> i) & 1 for b in got for i in range(8)][:nbits]
            out, ones, i = [], 0, 0
            while i < len(cb):
                out.append(cb[i])
                ones = ones + 1 if cb[i] else 0
                if ones == 6:
                    i += 1
                    assert cb[i] == 0, "stuff error"
                    ones = 0
                i += 1
            want = [int(x) for x in "00000001" + bits]          # SYNC (KJKJKJKK = 00000001 LSB first) + packet
            assert out[:len(want)] == want, f"{name} err={err}: decoded bits differ from valentyusb"
            n += 1
    dut._log.info(f"USB-LS RX of {n} valentyusb-encoded packets (tokens, handshakes, data; CRC5/CRC16, NRZI, stuffing, "
                  f"EOP) at 0/+-2% sender error: bits identical to the third-party encoder")


@cocotb.test()
async def chip_crc_and_tx_match_third_party(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(32)
    await load_table(c, 0xA001)
    # chip CRC engine vs valentyusb CRC16 for many payloads
    for _ in range(12):
        payload = [rng.getrandbits(8) for _ in range(rng.randint(0, 8))]
        crc = (await hw_crc(c, payload, 0xFFFF)) ^ 0xFFFF
        assert [crc & 0xFF, crc >> 8] == VU.crc16(payload), f"CRC16 {payload}"
    # chip TX: the pads must carry exactly the K/J levels valentyusb encodes (tokens + data + handshake)
    for name, bits in packets(rng)[2:3] + packets(rng)[4:5] + packets(rng)[6:8]:
        wrapped = VU.wrap_packet(bits, cycles=1)
        line = wrapped[:wrapped.index("_")]
        levels = [1 if ch == "K" else 0 for ch in line]
        levels = [0] * ((-len(levels)) % 8) + levels
        full, r, _ = PR.pack_lsb(levels)
        assert r == 0
        await c.load(0, P.usb_ls_packet(40))
        dec = UsbLsDecoder(40)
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
        await c.idle(150)
        c.observers.clear()
        assert not dec.errors, dec.errors
        pkt = dec.packets[0]
        assert pkt["bytes"] == to_bytes("00000001" + bits), f"{name}: TX bytes {pkt['bytes']}"
        assert pkt["nbits"] == len(bits) + 8, f"{name}: decoder bits {pkt['nbits']} vs {len(bits) + 8} (destuffed)"
        dut._log.info(f"chip USB-LS TX of valentyusb packet '{name}': SYNC/PID/data/CRC on the pads identical")
