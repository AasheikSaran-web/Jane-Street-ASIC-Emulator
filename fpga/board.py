"""PC-side driver for the FPGA build (same register API as the simulation driver).
Needs pyserial:  pip install pyserial   Port e.g. /dev/cu.usbserial-XXXX (Arty's FT2232 port B), 1 Mbaud."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import uasm  # noqa: E402

LANE_BASE = [0x000, 0x040, 0x080]
R_CTRL, R_DIV, R_CFG, R_IDLE, R_FIFO = 0, 1, 2, 3, 4
CTRL_START, CTRL_ABORT, CTRL_FLUSH, CTRL_CLEAR, CTRL_IDLE = 1, 2, 4, 8, 16


class Board:
    def __init__(self, port, baud=1_000_000):
        import serial
        self.s = serial.Serial(port, baud, timeout=1.0)
        self.s.reset_input_buffer()

    def write(self, addr, data):
        self.s.write(bytes([1, addr >> 8, addr & 0xFF]) + (data & 0xFFFFFFFF).to_bytes(4, "big"))
        a = self.s.read(1)
        if a != b"\xAA":
            raise IOError(f"no write ack at {addr:#x}: {a!r}")

    def read(self, addr):
        self.s.write(bytes([2, addr >> 8, addr & 0xFF]))
        r = self.s.read(4)
        if len(r) != 4 or r == b"\xEE" * 4:
            raise IOError(f"bad read at {addr:#x}: {r!r}")
        return int.from_bytes(r, "big")

    def lane_write(self, lane, reg, val):
        self.write(LANE_BASE[lane] + reg, val)

    def lane_read(self, lane, reg):
        return self.read(LANE_BASE[lane] + reg)

    def load(self, lane, prog, chain=False):
        if isinstance(prog, str):
            prog = uasm.assemble(prog)
        self.lane_write(lane, R_CTRL, CTRL_CLEAR if chain else CTRL_ABORT | CTRL_FLUSH | CTRL_CLEAR)
        for reg, val in prog.config_writes():
            if chain and reg == R_IDLE:
                continue
            self.lane_write(lane, reg, val)
        for i, w in enumerate(prog.words):
            self.lane_write(lane, 0x10 + i, w)
        if not chain:
            self.lane_write(lane, R_CTRL, CTRL_IDLE)
        return prog

    def push(self, lane, b):
        self.lane_write(lane, R_FIFO, b)

    def pop(self, lane):
        return self.lane_read(lane, R_FIFO)

    def start(self, lane):
        self.lane_write(lane, R_CTRL, CTRL_START)

    def status(self, lane):
        return self.lane_read(lane, R_CTRL)

    def wait_done(self, lane, timeout=2.0):
        t = time.time()
        while time.time() - t < timeout:
            st = self.status(lane)
            if not st & 1:
                return st
        raise TimeoutError("lane did not finish")
