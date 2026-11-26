"""CAN receive with ACK and error frames, built ONLY from generic blocks: the line receiver
(sample point, bit-stuff filter, reply sequencer), the CRC engine fed by the receiver, and a
host that sets the frame length once the header is known.  Frames come from an independent
third-party generator (Ken Tindell's canframe.py); the wire is checked bit by bit."""
import random

import cocotb

import protocols as PR
from chiplib import *
from third_party.canframe import CANFrame

LRX = 0x300


def lcfg(period):                       # level code, one pin, end on an idle run
    return 0 | period << 8 | 3 << 4


async def setup(c, N, sp_pct=75):
    await c.write(LRX + 1, lcfg(N))
    await c.write(LRX + 5, 0b1000)                      # start: A becomes 0 | end symbol: A == 1
    await c.write(LRX + 2, 1 | 0 << 8 | 1 << 12 | 1 << 13)   # A = pad1 (RXD), reply on pad0 (TXD), idle high
    await c.write(LRX + 6, 5 | 1 << 5 | 1 << 6 | 7 << 8)     # stuff after 5, CRC feed, stop on violation, idle run 7
    await c.write(LRX + 7, N * sp_pct // 100)
    await c.write(0xD4, 14 | 7 << 7)                    # CRC width 15
    await c.write(0xD3, 0x4599)


def ref_frame(ident, data, ext):
    if ext:
        return CANFrame(id_a=ident >> 18, id_b=ident & 0x3FFFF, ide=True, data=bytes(data), ack=1)
    return CANFrame(id_a=ident, data=bytes(data), ack=1)


def levels_of(bits, N, pre=3 * 60, post=40 * 60):
    return [1] * pre + [b for b in bits for _ in range(N)] + [1] * post


async def receive(c, N, sender_levels, with_fw=True):
    """Arm the receiver, play the sender, run the 'firmware', return (bytes, trace, status, bitcnt)."""
    await c.write(0xD0, 0)
    await c.write(LRX + 8, 0)
    await c.write(LRX + 9, 0)
    await c.write(LRX + 10, 0xFFFF | 1 << 16 | 1 << 19 | 6 << 24)   # error flag on a violation only
    await c.write(LRX + 0, 1 | 4 | 8)
    it = iter(sender_levels)
    tx, bus, oes = [], [], []

    def obs(ch):
        oe = int(ch.dut.uio_oe.value) & 1
        t = (int(ch.dut.uio_out.value) & 1) if oe else 1
        v = next(it, 1) & t
        ch.ext_drive(1, v)
        tx.append(t)
        oes.append(oe)
        bus.append(v)

    c.observers.append(obs)
    got, programmed = [], False
    for _ in range(len(sender_levels) // 20 + 50):
        st = await c.read(LRX + 0)
        if (st >> 8) & 0xF:
            got.append(await c.read(LRX + 3))
            if with_fw and not programmed and len(got) >= 2:
                ext = (got[1] >> 5) & 1
                need = 5 if ext else 3
                if len(got) >= need:
                    if ext:
                        dlc = (got[4] >> 3 & 1) << 3 | (got[4] >> 4 & 1) << 2 | (got[4] >> 5 & 1) << 1 | (got[4] >> 6 & 1)
                        hdr = 39
                    else:
                        dlc = (got[1] >> 7) << 3 | (got[2] & 1) << 2 | (got[2] >> 1 & 1) << 1 | (got[2] >> 2 & 1)
                        hdr = 19
                    E = hdr + 8 * min(dlc, 8) + 15
                    await c.write(LRX + 8, E)
                    await c.write(LRX + 9, (E + 1) | 1 << 16 | 1 << 17 | 0 << 20 | 1 << 24)               # ACK: CRC ok
                    await c.write(LRX + 10, (E + 3) | 1 << 16 | 2 << 17 | 1 << 19 | 0 << 20 | 6 << 24)     # error flag
                    programmed = True
            continue
        if (st >> 1) & 1:
            break
    await c.idle(8 * N)
    c.observers.remove(obs)
    c.ext_drive(1, None)
    st = await c.read(LRX + 0)
    nb = await c.read(LRX + 4)
    await c.write(LRX + 0, 2 | 4 | 8)
    c.oes = oes
    return got, tx, bus, st, nb


def dominant_windows(tx):
    w, start = [], None
    for i, v in enumerate(tx):
        if v == 0 and start is None:
            start = i
        if v == 1 and start is not None:
            w.append((start, i - start))
            start = None
    return w


def sof_index(bus):
    return bus.index(0)


def bits_from(got, n):
    return "".join(str((got[i // 8] >> (i % 8)) & 1) for i in range(n))


dbg = []


async def one_good(c, dut, N, ident, data, ext):
    ref = ref_frame(ident, data, ext)
    sbits = [int(b) for b in ref.bitseq()]
    lev = levels_of(sbits, N)
    got, tx, bus, st, nb = await receive(c, N, lev)
    t0 = lev.index(0)
    assert not (st >> 5) & 1, "no violation expected"
    # destuffed SOF..CRC must equal the reference's unstuffed fields
    exp = "".join(ref.fields[f] for f in ref.fieldnames[:ref.fieldnames.index("crc") + 1])
    assert bits_from(got, len(exp)) == exp, f"{ident:#x} ext={ext} data={data}\n got={bits_from(got, len(exp))}\n exp={exp}"
    assert (st >> 7) & 1, "CRC remainder must be zero for a good frame"
    # exactly one dominant window on the chip's TXD: the ACK slot
    w = dominant_windows(tx)
    ack_i = ref.fields_position["ack"].start
    assert len(w) == 1, f"expected exactly one TXD pulse, got {w}"
    s, ln = w[0]
    off = (s - t0) - ack_i * N
    dbg.append(off)
    assert 0 <= off <= 5 and abs(ln - N) <= 1, (off, ln)          # starts on the boundary (sync delay only)
    # exact bit count: kept bits through the CRC, delimiter, ACK, ACK delimiter, then 6 of the 7 idle-run bits
    assert nb == len(exp) + 9, (nb, len(exp) + 9)
    # TXD is actively held recessive for the whole reception (idle drive), not released
    assert all(c.oes[i] for i in range(t0 - 30, t0 + ack_i * N + N)), "TXD must be driven while receiving"
    # an independent decoder sees an ACKed frame on the wire
    wire = "".join(str(bus[t0 + k * N + N * 3 // 4]) for k in range(len(sbits) - 3))
    dec = CANFrame.from_bitseq(wire + "111")
    assert dec["ack"] == "0", f"third-party decoder must read the ACK slot dominant: {dec}"
    assert "stuff_error" not in dec
    return len(sbits)


@cocotb.test()
async def can_rx_ack_good_frames(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(1234)
    cases = [(0x123, [0xDE, 0xAD, 0xBE, 0xEF], False), (0x7FF, [], False), (0x000, [0xFF] * 8, False),
             (0x555, [0x55] * 8, False), (0x0F0, [0x00] * 8, False), (0x7FF, [0xFF], False)]
    cases += [(rng.getrandbits(11), [rng.getrandbits(8) for _ in range(rng.randint(0, 8))], False) for _ in range(8)]
    cases += [(rng.getrandbits(29), [rng.getrandbits(8) for _ in range(rng.randint(0, 8))], True) for _ in range(6)]
    cases += [(0x1FFFFFFF, [], True), (0x00000000, [0] * 8, True)]
    for N in (60, 120):
        await setup(c, N)
        tot = 0
        for ident, data, ext in (cases if N == 60 else cases[:6] + cases[-4:]):
            tot += await one_good(c, dut, N, ident, data, ext)
    dut._log.info("CAN RX with ACK: frames received at 1 Mb/s and 500 kb/s (std+ext, 0-8 bytes, worst-case stuffing), "
                  "destuffed bits equal the third-party reference, ACK slot driven dominant on the right bit, "
                  "independent decoder confirms the ACK")


@cocotb.test()
async def can_rx_crc_error_frame(dut):
    c = Chip(dut)
    await c.start()
    N = 60
    await setup(c, N)
    rng = random.Random(7)
    for ident, data, ext, flip in [(0x123, [1, 2, 3], False, 3), (0x2AA, [], False, 0), (0x1ABCDEF0, [9, 8], True, 14)]:
        ref = ref_frame(ident, data, ext)
        flds = ref.fieldnames[:ref.fieldnames.index("crc") + 1]
        un = [int(b) for f in flds for b in ref.fields[f]]
        un[len(un) - 15 + flip] ^= 1                                   # corrupt one CRC bit
        st_bits = PR.can_stuff(un) + [1, 1, 1] + [1] * 7
        lev = levels_of(st_bits, N)
        got, tx, bus, st, nb = await receive(c, N, lev)
        w = dominant_windows(tx)
        t0 = lev.index(0)
        end = len(PR.can_stuff(un))
        assert len(w) == 1, f"CRC error: expected only the error flag on TXD, got {w}"
        s, ln = w[0]
        assert abs((s - t0) - (end + 3) * N) <= 6, f"error flag must start after the ACK delimiter: {(s - t0) / N} vs {end + 3}"
        assert abs(ln - 6 * N) <= 3, f"error flag must be 6 bits long: {ln / N}"
        assert not (st >> 7) & 1
    dut._log.info("CAN RX CRC error: no ACK given, 6-bit dominant error flag starts right after the ACK delimiter (std and ext frames)")


@cocotb.test()
async def can_rx_stuff_error_frame(dut):
    c = Chip(dut)
    await c.start()
    N = 60
    await setup(c, N)
    # SOF, then six equal bits: the 6th must have been a stuff bit
    bad = [0] + [1] * 6 + [0, 1, 0, 1] + [1] * 10
    got, tx, bus, st, nb = await receive(c, N, levels_of(bad, N))
    w = dominant_windows(tx)
    t0 = levels_of(bad, N).index(0)
    assert (st >> 5) & 1, "violation flag must be set"
    assert len(w) == 1 and abs((w[0][0] - t0) - 7 * N) <= 6 and abs(w[0][1] - 6 * N) <= 3, w
    # a violation in the middle of a real frame (a stuff bit replaced by a repeat)
    rng = random.Random(3)
    for _ in range(4):
        ref = ref_frame(rng.getrandbits(11), [rng.getrandbits(8) for _ in range(4)], False)
        sb = [int(b) for b in ref.bitseq()]
        # locate the first stuff bit (position after any run of five)
        run, pos = 1, None
        for i in range(1, len(sb)):
            if run == 5:
                pos = i
                break
            run = run + 1 if sb[i] == sb[i - 1] else 1
        if pos is None:
            continue
        sb[pos] = sb[pos - 1]                                          # violate the rule
        lev = levels_of(sb, N)
        got, tx, bus, st, nb = await receive(c, N, lev)
        w = dominant_windows(tx)
        t0 = lev.index(0)
        assert (st >> 5) & 1
        assert len(w) == 1 and abs((w[0][0] - t0) - (pos + 1) * N) <= 6 and abs(w[0][1] - 6 * N) <= 3, (w, pos)
    dut._log.info("CAN RX stuff error: 6-bit error flag starts on the bit after the violation (header and in-frame cases)")


@cocotb.test()
async def sample_point_register_is_honoured(dut):
    """The first bit is taken `SPT` clocks after the start edge, not at mid-interval."""
    c = Chip(dut)
    await c.start()
    for N, spt in ((120, 90), (120, 30), (100, 80)):
        await c.write(LRX + 1, lcfg(N))
        await c.write(LRX + 5, 0b1000)
        await c.write(LRX + 2, 1)
        await c.write(LRX + 6, 0)
        await c.write(LRX + 7, spt)
        await c.write(LRX + 0, 1 | 4 | 8)
        await c.idle(40)
        t0 = c.cycle
        c.ext_drive(1, 0)
        seen = None
        while c.cycle - t0 < N + 40:
            if (await c.read(LRX + 4)) >= 1:
                seen = c.cycle - t0
                break
        c.ext_drive(1, None)
        await c.write(LRX + 0, 2 | 4 | 8)
        assert seen is not None and spt <= seen <= spt + 30, (N, spt, seen)
    dut._log.info("sample point register: first bit taken at the programmed clock count")
