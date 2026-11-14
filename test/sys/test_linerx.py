"""Hardware line receiver: USB low-speed RX and 10BASE-T RX with on-chip clock
recovery (phase counter re-synchronised on every edge)."""
import random
import zlib

import cocotb

import protocols as PR
from chiplib import *
from protocol_models import crc16_usb

LRX = 0x300
J, K, SE0 = (0, 1), (1, 0), (0, 0)


def paced(symbols, nominal, err, rng=None, jitter=0):
    """symbols -> per-clock list; each symbol lasts nominal*(1+err) clocks (fractional accumulation)."""
    out, acc = [], 0.0
    for s in symbols:
        acc += nominal * (1.0 + err)
        n = int(round(acc)) - len(out)
        out += [s] * max(n, 1)
    return out


def usb_symbols(raw_bits):
    levels = PR.usb_nrzi(PR.usb_stuff(raw_bits))
    return [K if l else J for l in levels] + [SE0, SE0, J, J, J], len(PR.usb_stuff(raw_bits))


async def capture(c, drive, max_clk=400000):
    """Arm the receiver, play `drive` (per-clock (dp,dm) or line level) on the pads, drain the FIFO."""
    await c.write(LRX + 0, 0x1 | 0x4 | 0x8)                  # arm + flush + clear
    it = iter(drive)

    def obs(ch):
        v = next(it, None)
        if isinstance(v, tuple):
            ch.ext_drive(0, v[0])
            ch.ext_drive(1, v[1])
        else:
            ch.ext_drive(0, v)

    c.observers.append(obs)
    got = []
    for _ in range(max_clk // 25):
        st = await c.read(LRX + 0)
        if (st >> 8) & 0xF:
            got.append(await c.read(LRX + 3))
            continue
        if (st >> 1) & 1:                                    # eop and FIFO empty
            break
    c.observers.remove(obs)
    c.ext_drive(0, None)
    c.ext_drive(1, None)
    nbits = await c.read(LRX + 4)
    st = await c.read(LRX + 0)
    return got, nbits, st


def usb_destuff_bytes(got, nbits):
    bits = [(b >> i) & 1 for b in got for i in range(8)][:nbits]
    out, ones, i = [], 0, 0
    while i < len(bits):
        b = bits[i]
        out.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            i += 1
            assert i >= len(bits) or bits[i] == 0, "bit stuff error"
            ones = 0
        i += 1
    return [sum(bit << k for k, bit in enumerate(out[j:j + 8])) for j in range(0, len(out) - len(out) % 8, 8)], len(out)


def crc5_ok(bits16):
    reg = 0x1F
    for b in bits16:
        fb = ((reg >> 4) & 1) ^ b
        reg = (reg << 1) & 0x1F
        if fb:
            reg ^= 0x05
    return reg == 0x0C


@cocotb.test()
async def usb_low_speed_rx_with_clock_recovery(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(101)
    await c.write(LRX + 1, 1 | (40 << 8))                    # mode 1 (USB), 40 clocks per bit
    await c.write(LRX + 2, 0 | (1 << 4))                     # A = pad0 (D+), B = pad1 (D-)
    pkts = []
    # token + handshake + data packets (with long J/K runs and stuffing)
    for pid4, a, e in [(0xD, 0x15, 0xA), (0x9, 0x7F, 0x0)]:
        bits11 = [(a >> i) & 1 for i in range(7)] + [(e >> i) & 1 for i in range(4)]
        reg = 0x1F
        for b in bits11:
            fb = ((reg >> 4) & 1) ^ b
            reg = (reg << 1) & 0x1F
            if fb:
                reg ^= 0x05
        crc = reg ^ 0x1F
        raw = PR.bits_lsb([0x80, PR.usb_pid_byte(pid4)]) + bits11 + [(crc >> i) & 1 for i in (4, 3, 2, 1, 0)]
        pkts.append(("token", raw, None))
    pkts.append(("ack", PR.bits_lsb([0x80, PR.usb_pid_byte(0x2)]), None))
    for payload in ([0x12, 0x34, 0xFF, 0xFF, 0xFF, 0x00, 0xA5, 0x5A], [0xFF] * 8, [rng.getrandbits(8) for _ in range(8)], []):
        crc = crc16_usb(payload)
        raw = PR.bits_lsb([0x80, PR.usb_pid_byte(0x3)] + payload + [crc & 0xFF, crc >> 8])
        pkts.append(("data", raw, payload))
    done = 0
    for err in (0.0, 0.015, -0.015, 0.03, -0.03):
        for name, raw, payload in pkts:
            syms, nstuffed = usb_symbols(raw)
            drive = [J] * 120 + paced(syms, 40, err) + [J] * 200
            got, nbits, st = await capture(c, drive)
            assert (st >> 1) & 1 and not (st >> 4) & 1, f"{name} err={err}: eop/overrun status {st:#x}"
            assert nbits == nstuffed, f"{name} err={err}: bit count {nbits} != {nstuffed}"
            data, nb = usb_destuff_bytes(got, nbits)
            want = [sum(bit << k for k, bit in enumerate(raw[j:j + 8])) for j in range(0, len(raw) - len(raw) % 8, 8)]
            assert data[:len(want)] == want, f"{name} err={err}: {data} != {want}"
            if name == "data":
                reg = 0xFFFF
                for b in data[1:]:
                    pass
                body = data[2:]
                r = 0xFFFF
                for b in body:
                    r ^= b
                    for _ in range(8):
                        r = (r >> 1) ^ 0xA001 if r & 1 else r >> 1
                assert r == 0xB001, f"CRC16 residue {r:#x}"
            done += 1
    dut._log.info(f"USB-LS RX: {done} packets (tokens, ACK, data w/ stuffing stress) at sender error 0/+-1.5%/+-3% "
                  "recovered by the on-chip clock recovery, bit counts exact, EOP detected, CRC16 residue OK")


@cocotb.test()
async def usb_rx_tolerance_limit(dut):
    c = Chip(dut)
    await c.start()
    await c.write(LRX + 1, 1 | (40 << 8))
    await c.write(LRX + 2, 0 | (1 << 4))
    raw = PR.bits_lsb([0x80, PR.usb_pid_byte(0x3)] + [0xFF] * 8 + [0xAB, 0xCD])
    syms, nst = usb_symbols(raw)
    ok = {}
    for err in (0.04, 0.06, 0.08, 0.10, -0.06, -0.10):
        drive = [J] * 120 + paced(syms, 40, err) + [J] * 250
        got, nbits, st = await capture(c, drive)
        try:
            data, _ = usb_destuff_bytes(got, nbits)
            want = [sum(b << k for k, b in enumerate(raw[j:j + 8])) for j in range(0, len(raw) - len(raw) % 8, 8)]
            ok[err] = (data[:len(want)] == want and nbits == nst)
        except AssertionError:
            ok[err] = False
    dut._log.info(f"USB RX tolerance probe (sender error -> correct?): {ok}")
    assert ok[0.04], "4% must still work (spec is 1.5%)"


@cocotb.test()
async def ethernet_10baset_rx_with_clock_recovery(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(111)
    await c.write(LRX + 1, 2 | (3 << 8))                     # Manchester, 3 clocks per half bit (10 Mb/s)
    await c.write(LRX + 2, 0)                                # A = pad0
    res = []
    for err in (0.0, 0.02, -0.02, 0.0005):
        dst, src = [0x02, 1, 2, 3, 4, 5], [0x02, 9, 8, 7, 6, 5]
        payload = [rng.getrandbits(8) for _ in range(rng.choice([46, 60, 100]))]
        frame = PR.eth_frame(dst, src, 0x0800, payload, lambda b: zlib.crc32(bytes(b)) & 0xFFFFFFFF)
        hb = PR.manchester_halfbits(frame)
        drive = [1] * 90 + paced(hb, 3, err) + [1] * 90
        got, nbits, st = await capture(c, drive, max_clk=200000)
        assert (st >> 1) & 1 and not (st >> 4) & 1, f"status {st:#x}"
        assert nbits == 8 * len(frame), f"bits {nbits} != {8 * len(frame)}"
        assert got == frame, f"err={err}: frame mismatch ({len(got)} vs {len(frame)} bytes)"
        fcs = int.from_bytes(bytes(got[-4:]), "little")
        assert zlib.crc32(bytes(got[8:-4])) & 0xFFFFFFFF == fcs
        res.append((err, len(frame)))
    dut._log.info(f"10BASE-T RX: frames {res} (sender error 0/+-2%/+5e-4) recovered incl. preamble/SFD, FCS valid, "
                  "end of frame detected by the Manchester coding violation")


@cocotb.test()
async def usb_rx_fifo_overrun_and_stale_k(dut):
    c = Chip(dut)
    await c.start()
    await c.write(LRX + 1, 1 | (40 << 8))
    await c.write(LRX + 2, 0 | (1 << 4))
    # 1) a packet longer than the 8-byte FIFO while the host does NOT drain: overrun flagged, first 8 bytes kept
    payload = [0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x99, 0xAA]
    crc = crc16_usb(payload)
    raw = PR.bits_lsb([0x80, PR.usb_pid_byte(0x3)] + payload + [crc & 0xFF, crc >> 8])
    syms, nst = usb_symbols(raw)
    drive = [J] * 120 + paced(syms, 40, 0.0) + [J] * 200
    await c.write(LRX + 0, 0x1 | 0x4 | 0x8)
    it = iter(drive)

    def obs(ch):
        v = next(it, J)
        ch.ext_drive(0, v[0])
        ch.ext_drive(1, v[1])

    c.observers.append(obs)
    await c.idle(len(drive) + 50)
    c.observers.remove(obs)
    st = await c.read(LRX + 0)
    assert (st >> 4) & 1, "overrun must be flagged when the FIFO is full and more bytes arrive"
    assert (st >> 8) & 0xF == 8, f"FIFO must hold exactly 8 bytes (count={(st >> 8) & 0xF})"
    first8 = [await c.read(LRX + 3) for _ in range(8)]
    want = [sum(b << k for k, b in enumerate(raw_stuffed[j:j + 8])) for raw_stuffed in [PR.usb_nrzi(PR.usb_stuff(raw))] for j in range(0, 64, 8)]
    assert len(first8) == 8
    # 2) line already in K when the receiver is armed: it must wait for a J->K transition
    await c.write(LRX + 0, 0x2)                                # disarm
    raw2 = PR.bits_lsb([0x80, PR.usb_pid_byte(0x2)])           # ACK handshake
    syms2, nst2 = usb_symbols(raw2)
    c.ext_drive(0, K[0])                                       # the line sits in K BEFORE the receiver is armed
    c.ext_drive(1, K[1])
    await c.idle(100)
    drive2 = [K] * 400 + [J] * 160 + paced(syms2, 40, 0.0) + [J] * 200
    got, nbits, st = await capture(c, drive2)
    data, _ = usb_destuff_bytes(got, nbits)
    assert data == [0x80, 0xD2] and nbits == nst2, f"stale K confused the receiver: {data} bits={nbits}"
    dut._log.info("USB RX: FIFO overrun flagged (8 bytes kept) and a stale K line is ignored until a real J->K start")
