"""10BASE-T framing against third-party code: scapy builds and dissects the Ethernet/IP/UDP frames, crccheck gives
the FCS.  (The Manchester line coding itself has no third-party reference here; its polarity is the project's.)"""
import random

import cocotb
import crccheck.crc as crccheck
from scapy.layers.inet import IP, UDP
from scapy.layers.l2 import Ether
from scapy.packet import Raw

import programs as P
import protocols as PR
from chiplib import *
from protocol_models import ManchesterDecoder
from test_extra import hw_crc, load_table
from test_linerx import capture, paced, setup_two_phase


def scapy_frame(rng, n):
    pkt = (Ether(dst="02:11:22:33:44:55", src="02:aa:bb:cc:dd:ee") / IP(src="10.0.0.1", dst="10.0.0.2") /
           UDP(sport=1234, dport=5678) / Raw(bytes(rng.getrandbits(8) for _ in range(n))))
    body = bytes(pkt)
    return pkt, body + bytes(max(0, 60 - len(body)))            # pad to the 64-byte minimum (incl. FCS)


@cocotb.test()
async def chip_tx_frames_dissect_in_scapy(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(51)
    await load_table(c, 0xEDB88320)
    for n in (18, 100, 400):
        pkt, body = scapy_frame(rng, n)
        fcs = (await hw_crc(c, list(body), 0xFFFFFFFF)) ^ 0xFFFFFFFF
        assert fcs == crccheck.Crc32.calc(body), "chip FCS != crccheck CRC-32"
        frame = [0x55] * 7 + [0xD5] + list(body) + list(fcs.to_bytes(4, "little"))
        lane_bytes, r, _ = PR.pack_lsb(PR.manchester_halfbits(frame))
        H = 3
        await c.load(0, P.manchester_tx(H))
        dec = ManchesterDecoder(H)
        c.observers.append(lambda ch: dec.feed(ch.uio(0)))
        for b in lane_bytes[:4]:
            await c.push(0, b)
        rest = lane_bytes[4:]
        await c.start_lane(0)
        while rest:
            await c.push(0, rest.pop(0))
            await c.idle(8 * H - 15)
        await c.wait_done(0, gap=10)
        await c.idle(60)
        c.observers.clear()
        assert not dec.errors, dec.errors[:3]
        got = bytes(dec.frames[0]["bytes"])
        assert got[:8] == bytes([0x55] * 7 + [0xD5])
        parsed = Ether(got[8:-4])
        assert parsed[IP].src == "10.0.0.1" and parsed[UDP].dport == 5678 and bytes(parsed[Raw])[:n] == bytes(pkt[Raw])
        assert crccheck.Crc32.calc(got[8:-4]) == int.from_bytes(got[-4:], "little")
        dut._log.info(f"chip 10BASE-T TX of a {len(got)}-byte frame: scapy dissects Ether/IP/UDP, FCS == crccheck CRC-32")


@cocotb.test()
async def chip_rx_of_scapy_frames(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(52)
    await setup_two_phase(c)
    for n, err in [(18, 0.0), (200, 0.02), (700, -0.02)]:
        pkt, body = scapy_frame(rng, n)
        fcs = crccheck.Crc32.calc(body)
        frame = [0x55] * 7 + [0xD5] + list(body) + list(fcs.to_bytes(4, "little"))
        drive = [1] * 90 + paced(PR.manchester_halfbits(frame), 3, err) + [1] * 90
        got, nbits, st = await capture(c, drive, max_clk=400000)
        assert (st >> 1) & 1 and not (st >> 4) & 1, f"status {st:#x}"
        assert bytes(got) == bytes(frame), f"n={n} err={err}: frame differs"
        parsed = Ether(bytes(got[8:-4]))
        assert parsed[UDP].sport == 1234 and crccheck.Crc32.calc(bytes(got[8:-4])) == int.from_bytes(bytes(got[-4:]), "little")
        dut._log.info(f"chip 10BASE-T RX of a scapy frame ({len(frame)} bytes, sender error {err:+.0%}): bytes identical, "
                      "FCS valid by crccheck")
