"""CAN TX checked against an INDEPENDENT third-party reference (Ken Tindell's
canframe.py, MIT, tools/third_party).  The raw bus waveform the chip produces
is sampled per bit and must equal the reference frame bit-for-bit (stuff bits,
CRC-15, delimiters, ACK, EOF), and the reference decoder must parse it back."""
import random

import cocotb

from chiplib import *
from test_can import can_send, N
from third_party.canframe import CANFrame


def sample_bits(trace, n):
    i0 = trace.index(0)                       # SOF falling edge
    return "".join(str(trace[i0 + k * N + N // 2]) for k in range((len(trace) - i0) // N))


async def check(c, dut, ident, data, ext):
    trace = []
    await can_send(c, ident, data, ext=ext, trace=trace)
    await c.lane_write(0, R_CTRL, CTRL_FLUSH | CTRL_CLEAR)
    ref = (CANFrame(id_a=ident >> 18, id_b=ident & 0x3FFFF, ide=True, data=bytes(data), ack=0) if ext
           else CANFrame(id_a=ident, data=bytes(data), ack=0))
    exp = ref.bitseq()[:-3]                  # drop interframe space
    got = sample_bits(trace, N)[:len(exp)]
    assert got == exp, f"ID {ident:#x} ext={ext} data={data}\n chip={got}\n ref ={exp}"
    dec = CANFrame.from_bitseq(got + "111")
    assert "stuff_error" not in dec, dec
    return len(exp)


@cocotb.test()
async def can_matches_third_party_reference(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(2027)
    cases = [(0x123, [0xDE, 0xAD, 0xBE, 0xEF], False), (0x7FF, [], False), (0x000, [0xFF] * 8, False),
             (0x555, [0x55] * 8, False), (0x0F0, [0x00] * 8, False)]
    cases += [(rng.getrandbits(11), [rng.getrandbits(8) for _ in range(rng.randint(0, 8))], False) for _ in range(12)]
    cases += [(rng.getrandbits(29), [rng.getrandbits(8) for _ in range(rng.randint(0, 8))], True) for _ in range(8)]
    total = 0
    for ident, data, ext in cases:
        total += await check(c, dut, ident, data, ext)
    dut._log.info(f"CAN vs third-party canframe.py: {len(cases)} frames ({total} bits incl. stuffing) identical bit-for-bit")
