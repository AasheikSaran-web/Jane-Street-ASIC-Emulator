"""UART against the third-party cocotbext-uart models (Alex Forencich, MIT)."""
import random

import cocotb
from cocotbext.uart import UartSink, UartSource

import programs as P
from chiplib import *

LANE = 0
DIV = 500                      # clocks per bit; 16 ns clock -> 125000 baud
BAUD = int(1e9 / (DIV * 16))


@cocotb.test()
async def chip_tx_to_third_party_sink(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(11)
    for nbits, stop in [(8, 1), (8, 2), (7, 1), (5, 1)]:
        sink = UartSink(dut.p0, baud=BAUD, bits=nbits, stop_bits=stop)
        data = [rng.getrandbits(nbits) for _ in range(4)]
        await c.load(LANE, P.uart_tx(DIV, nbits, None, stop))
        for b in data:
            await c.push(LANE, b)
        await c.start_lane(LANE)
        await c.wait_done(LANE)
        await c.idle(2 * DIV)
        got = list(await sink.read(4))
        assert got == data, f"{nbits}N{stop}: sink got {got} want {data}"
        dut._log.info(f"third-party UartSink {nbits}N{stop}: {got} == sent")
        sink._run_cr.kill()


@cocotb.test()
async def third_party_source_to_chip_rx(dut):
    c = Chip(dut)
    await c.start()
    rng = random.Random(12)
    for nbits, stop in [(8, 1), (8, 2), (7, 1)]:
        data = [rng.getrandbits(nbits) for _ in range(4)]
        await c.load(LANE, P.uart_rx(DIV // 2, nbits, None, True))
        await c.start_lane(LANE)
        src = UartSource(dut.d0, baud=BAUD, bits=nbits, stop_bits=stop)
        await src.write(bytes(data))
        await src.wait()
        await c.idle(2 * DIV)
        st = await c.status(LANE)
        got = [await c.pop(LANE) for _ in range(status_rxcount(st))]
        if nbits < 8:
            got = [g >> (8 - nbits) for g in got]
        assert got == data, f"{nbits}N{stop}: chip got {got} want {data}"
        dut._log.info(f"chip RX from third-party UartSource {nbits}N{stop}: {got} == sent")
        src._run_cr.kill()
        await c.lane_write(LANE, R_CTRL, CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
