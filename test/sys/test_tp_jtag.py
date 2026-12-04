"""JTAG master against the third-party cocotbext-jtag JTAGMonitor (Daxzio, MIT): an independent TAP state machine
that decodes what the chip put on TCK/TMS/TDI and what came back on TDO."""
import cocotb
from cocotbext.jtag import JTAGBus, JTAGMonitor

import programs as P
from chiplib import *
from protocol_models import JtagTap
from test_more import jtag_data, jtag_tms


@cocotb.test()
async def chip_jtag_master_decoded_by_third_party_monitor(dut):
    c = Chip(dut)
    await c.start()
    tap = JtagTap(0x4BA00477)
    c.observers.append(lambda ch: ch.ext_drive(3, tap.feed(ch.uio(0), ch.uio(1), ch.uio(2))))
    bus = JTAGBus(dut, signals={"tck": "p0", "tms": "p1", "tdi": "p2", "tdo": "p3"})
    mon = JTAGMonitor(bus, logging_enabled=False)
    await jtag_tms(c, [1] * 7 + [1, 1, 1, 1, 1, 0, 1, 0, 0], first=True)
    await jtag_data(c, [0, 0, 0, 0])                                    # IDCODE scan
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    await jtag_tms(c, [0, 0, 0, 0, 1, 1, 0, 0])
    await jtag_data(c, [0x10 << 3])                                     # IR <- USER
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    await jtag_tms(c, [0, 0, 0, 0, 0, 1, 0, 0])
    await jtag_data(c, [0xEF, 0xBE])                                    # DR write 0xBEEF
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    await jtag_tms(c, [0, 0, 0, 0, 0, 1, 0, 0])
    await jtag_data(c, [0, 0])                                          # DR read back
    await jtag_tms(c, [1, 0, 0, 0, 0, 0, 0, 0])
    await c.idle(50)
    txns = list(mon.queue_txn)
    for t in txns:
        dut._log.info(f"third-party JTAGMonitor txn: {t}")
    assert len(txns) == 3, f"monitor saw {len(txns)} DR scans"
    assert txns[0].dr_cnt == 32 and txns[0].tdo == 0x4BA00477, f"IDCODE scan: {txns[0]}"
    assert txns[1].dr_cnt == 16 and txns[1].tdi == 0xBEEF and txns[1].tdo == 0, f"DR write: {txns[1]}"
    assert txns[2].dr_cnt == 16 and txns[2].tdo == 0xBEEF and txns[2].tdi == 0, f"DR readback: {txns[2]}"
    dut._log.info("chip JTAG master vs third-party JTAGMonitor: 32-bit IDCODE scan, 16-bit DR write and readback decoded identically")
