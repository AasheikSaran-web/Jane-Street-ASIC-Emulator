"""General CRC engine: Rocksoft catalogue check values (independent evidence) + random configs vs a bit-serial reference."""
import random

import cocotb

from chiplib import *

CHECK = list(b"123456789")
# (name, width, poly, init, refin, refout, xorout, check)  - values from the public CRC catalogue
CATALOGUE = [
    ("CRC-32 (Ethernet)", 32, 0x04C11DB7, 0xFFFFFFFF, True, True, 0xFFFFFFFF, 0xCBF43926),
    ("CRC-32/BZIP2", 32, 0x04C11DB7, 0xFFFFFFFF, False, False, 0xFFFFFFFF, 0xFC891918),
    ("CRC-32C (iSCSI)", 32, 0x1EDC6F41, 0xFFFFFFFF, True, True, 0xFFFFFFFF, 0xE3069283),
    ("CRC-16/USB", 16, 0x8005, 0xFFFF, True, True, 0xFFFF, 0xB4C8),
    ("CRC-16/ARC", 16, 0x8005, 0x0000, True, True, 0x0000, 0xBB3D),
    ("CRC-16/CCITT-FALSE", 16, 0x1021, 0xFFFF, False, False, 0x0000, 0x29B1),
    ("CRC-16/XMODEM", 16, 0x1021, 0x0000, False, False, 0x0000, 0x31C3),
    ("CRC-16/KERMIT", 16, 0x1021, 0x0000, True, True, 0x0000, 0x2189),
    ("CRC-15/CAN", 15, 0x4599, 0x0000, False, False, 0x0000, 0x059E),
    ("CRC-8", 8, 0x07, 0x00, False, False, 0x00, 0xF4),
    ("CRC-8/MAXIM (1-Wire)", 8, 0x31, 0x00, True, True, 0x00, 0xA1),
    ("CRC-5/USB", 5, 0x05, 0x1F, True, True, 0x1F, 0x19),
    ("CRC-7/MMC", 7, 0x09, 0x00, False, False, 0x00, 0x75),
    ("CRC-24/OPENPGP", 24, 0x864CFB, 0xB704CE, False, False, 0x000000, 0x21CF02),
    ("CRC-12/DECT", 12, 0x80F, 0x000, False, False, 0x000, 0xF5B),
]


def crc_ref(data, width, poly, init, refin, refout, xorout, nbits=8):
    mask = (1 << width) - 1
    crc = init & mask
    for byte in data:
        bits = [(byte >> k) & 1 for k in range(nbits)] if refin else [(byte >> (nbits - 1 - k)) & 1 for k in range(nbits)]
        for b in bits:
            fb = ((crc >> (width - 1)) & 1) ^ b
            crc = (crc << 1) & mask
            if fb:
                crc ^= poly & mask
    if refout:
        crc = int(format(crc, f"0{width}b")[::-1], 2)
    return (crc ^ xorout) & mask


@cocotb.test()
async def crc_engine_matches_catalogue_and_reference(dut):
    c = Chip(dut)
    await c.start()
    for name, w, poly, init, ri, ro, xo, check in CATALOGUE:
        assert crc_ref(CHECK, w, poly, init, ri, ro, xo) == check, f"reference model wrong for {name}"
        await crc_configure(c, w, poly, ri, ro)
        got = await crc_run(c, CHECK, init, xo, w)
        assert got == check, f"{name}: hardware {got:#x} != catalogue {check:#x}"
    rng = random.Random(171)
    for _ in range(150):                                         # random widths/polys/bit counts vs the reference
        w = rng.randint(1, 32)
        poly = rng.getrandbits(w)
        ri, ro = bool(rng.getrandbits(1)), bool(rng.getrandbits(1))
        nb = rng.randint(1, 8)
        init, xo = rng.getrandbits(w), rng.getrandbits(w)
        data = [rng.getrandbits(8) for _ in range(rng.randint(0, 6))]
        await crc_configure(c, w, poly, ri, ro, nb)
        got = await crc_run(c, data, init, xo, w)
        want = crc_ref(data, w, poly, init, ri, ro, xo, nb)
        assert got == want, f"w={w} poly={poly:#x} refin={ri} refout={ro} nb={nb}: {got:#x} != {want:#x}"
    dut._log.info(f"CRC engine: {len(CATALOGUE)} catalogue algorithms (widths 5-32, both bit orders) match published check values; "
                  "150 random width/poly/bit-count configs match the bit-serial reference")
