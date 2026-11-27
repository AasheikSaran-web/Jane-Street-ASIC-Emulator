#!/usr/bin/env python3
"""Hardware self-test for the Arty build.  Fit ONE jumper wire between Pmod JA pin 1 (uio0, lane0 p0) and
JA pin 7 (uio4, lane1 p0) for the UART loopback; everything else needs no wiring.
Usage: python fpga/selftest.py /dev/cu.usbserial-XXXX"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
from board import Board  # noqa: E402
import programs as P  # noqa: E402


def check(name, ok, info=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {info}")
    return ok


def crc32(b, data):
    b.write(0xD4, 31 | 1 << 5 | 1 << 6 | 7 << 7)
    b.write(0xD3, 0x04C11DB7)
    b.write(0xD0, 0xFFFFFFFF)
    for d in data:
        b.write(0xD1, d)
        while b.read(0xD2) & 1:
            pass
    return b.read(0xD0) ^ 0xFFFFFFFF


def loop(b, div, sent):
    """lane1 receives (half-bit = div/2), lane0 transmits; returns the received bytes."""
    b.load(1, P.uart_rx(div // 2))
    b.start(1)
    b.load(0, P.uart_tx(div))
    for x in sent[:4]:
        b.push(0, x)
    b.start(0)
    rest = sent[4:]
    got = []
    while rest or b.status(0) & 1:                      # keep both FIFOs (4 deep) moving
        if rest and (b.status(0) >> 9) & 7 < 3:
            b.push(0, rest.pop(0))
        for _ in range((b.status(1) >> 12) & 7):
            got.append(b.pop(1))
    for _ in range(400):
        n = (b.status(1) >> 12) & 7
        for _ in range(n):
            got.append(b.pop(1))
        if len(got) >= len(sent):
            break
    b.lane_write(1, 0, 2 | 4 | 8)
    return got


def main(port):
    b = Board(port)
    ok = True
    ok &= check("chip ID", b.read(0xC2) == 0x50454D31)
    rng = random.Random(1)
    vals = [rng.getrandbits(32) for _ in range(8)]
    for v in vals:
        b.write(0xC3, v)
    ok &= check("register write/read", b.read(0xC3) == vals[-1])
    ok &= check("CRC-32 of '123456789'", crc32(b, b"123456789") == 0xCBF43926)
    # UART loopback: lane0 TX (uio0) -> jumper -> lane1 RX (uio4)
    ok &= check("UART loopback 1 Mbaud, 4 bytes preloaded (JA1-JA7 jumper)", loop(b, 60, [0x55, 0xA3, 0x7E, 0xFF]) == [0x55, 0xA3, 0x7E, 0xFF])
    data = [0x55, 0xA3, 0x7E, 0x00, 0xFF, 0x81]
    ok &= check("UART loopback 60 kbaud, 6 bytes streamed", loop(b, 1000, data) == data)
    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
