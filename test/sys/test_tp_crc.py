"""CRC engine against every algorithm of the third-party crccheck library (195 classes, Martin Scharrer, GPL-free
MIT-style) plus crcmod and zlib: the chip must give the library's value for random data."""
import inspect
import random
import zlib

import cocotb
import crccheck.crc as CC
import crcmod.predefined as CM

from chiplib import *


def algorithms():
    seen, out = set(), []
    for name, cls in vars(CC).items():
        if inspect.isclass(cls) and name.startswith("Crc") and hasattr(cls, "_poly") and 1 <= cls._width <= 32:
            key = (cls._width, cls._poly, cls._initvalue, cls._reflect_input, cls._reflect_output, cls._xor_output)
            if key not in seen:
                seen.add(key)
                out.append((name, cls))
    return out


@cocotb.test()
async def crc_engine_vs_crccheck_catalogue(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(41)
    algs = algorithms()
    for name, cls in algs:
        w = cls._width
        await crc_configure(c, w, cls._poly, bool(cls._reflect_input), bool(cls._reflect_output))
        for data in (list(b"123456789"), [rng.getrandbits(8) for _ in range(rng.randint(1, 12))]):
            got = await crc_run(c, data, cls._initvalue, cls._xor_output, w)
            want = cls.calc(bytes(data))
            assert got == want, f"{name} (w={w}): chip {got:#x} != crccheck {want:#x} for {bytes(data).hex()}"
    dut._log.info(f"CRC engine: {len(algs)} distinct crccheck algorithms (width 1-32; every reflect/init/xor variant) "
                  "give identical results on the chip for the check string and random data")


@cocotb.test()
async def crc_engine_vs_crcmod_and_zlib(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(42)
    cases = [("crc-32", 32, 0x04C11DB7, 0xFFFFFFFF, True, True, 0xFFFFFFFF), ("crc-16", 16, 0x8005, 0, True, True, 0),
             ("crc-ccitt-false", 16, 0x1021, 0xFFFF, False, False, 0), ("crc-8", 8, 0x07, 0, False, False, 0),
             ("crc-8-maxim", 8, 0x31, 0, True, True, 0), ("crc-16-usb", 16, 0x8005, 0xFFFF, True, True, 0xFFFF)]
    for name, w, poly, init, ri, ro, xo in cases:
        fn = CM.mkPredefinedCrcFun(name)
        await crc_configure(c, w, poly, ri, ro)
        for _ in range(6):
            data = [rng.getrandbits(8) for _ in range(rng.randint(1, 20))]
            got = await crc_run(c, data, init, xo, w)
            assert got == fn(bytes(data)), f"{name}: chip {got:#x} != crcmod {fn(bytes(data)):#x}"
            if name == "crc-32":
                assert got == zlib.crc32(bytes(data)), "zlib disagrees"
    dut._log.info("CRC engine == crcmod for CRC-32/16/CCITT/8/8-MAXIM/16-USB and == zlib.crc32 on random frames")
