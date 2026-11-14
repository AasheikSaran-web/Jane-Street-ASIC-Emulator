"""Independent, pure-Python protocol endpoints used as third-party checkers.

These know the PROTOCOLS only (UART/SPI/I2C/USB/Manchester/PS2 specs), never
the lane microcode: a design bug cannot hide by being copied into both sides.
All models are clocked once per chip clock with the resolved line levels.
"""
import zlib


# --------------------------------------------------------------------- UART
class UartMonitor:
    """Decodes a UART line, sampling mid-bit at the NOMINAL baud, and also
    checks that every transition lies on the bit grid anchored at the start
    edge (exact timing check, +-tol clocks)."""

    def __init__(self, div, nbits=8, parity=None, stop=1, tol=1):
        self.div, self.nbits, self.parity, self.stop, self.tol = div, nbits, parity, stop, tol
        self.total = 1 + nbits + (1 if parity else 0) + stop
        self.frames, self.timing_errors = [], []
        self.prev, self.t, self.active = 1, 0, False

    def feed(self, level):
        t, self.t = self.t, self.t + 1
        if not self.active:
            if self.prev == 1 and level == 0:
                self.active, self.t0, self.bits, self.edges = True, t, [], []
        else:
            if level != self.prev:
                self.edges.append(t)
            n = len(self.bits)
            if t - self.t0 == n * self.div + self.div // 2:
                self.bits.append(level)
                if len(self.bits) == self.total:
                    self._finish()
        self.prev = level

    def _finish(self):
        b = self.bits
        data = b[1:1 + self.nbits]
        val = sum(bit << i for i, bit in enumerate(data))
        pos = 1 + self.nbits
        par_ok = True
        if self.parity:
            ones = sum(data) + b[pos]
            par_ok = (ones % 2 == 0) if self.parity == "even" else (ones % 2 == 1)
            pos += 1
        stop_ok = all(x == 1 for x in b[pos:pos + self.stop])
        for e in self.edges:
            off = (e - self.t0) % self.div
            if min(off, self.div - off) > self.tol:
                self.timing_errors.append((e - self.t0, off))
        self.frames.append(dict(byte=val, start_ok=(b[0] == 0), stop_ok=stop_ok,
                                parity_ok=par_ok, t0=self.t0))
        self.active = False


def uart_levels(data, div, nbits=8, parity=None, stop=1, gap_bits=0, err=0.0, idle_bits=2):
    """Per-clock line levels for a UART transmission (external sender).
    err = fractional baud error of the sender (+ = slower)."""
    out = [1] * (idle_bits * div)
    acc = 0.0

    def bit(v):
        nonlocal acc
        acc += div * (1.0 + err)
        n = int(round(acc)) - len(out_bits_clocks)
        out_bits_clocks.extend([v] * max(n, 1))

    out_bits_clocks = []
    for byte in data:
        bits = [0] + [(byte >> i) & 1 for i in range(nbits)]
        if parity:
            ones = sum(bits[1:])
            bits.append(ones % 2 if parity == "even" else 1 - ones % 2)
        bits += [1] * stop
        for v in bits:
            bit(v)
        for _ in range(gap_bits):
            bit(1)
    return out + out_bits_clocks + [1] * (3 * div)


# ---------------------------------------------------------------------- SPI
class SpiSlave:
    def __init__(self, mode, tx_bytes, lsb=False):
        self.lsb = lsb
        self.cpol, self.cpha = mode >> 1 & 1, mode & 1
        self.tx = list(tx_bytes)
        self.rx_bytes, self.violations = [], []
        self.cs_prev, self.sck_prev = 1, self.cpol
        self.miso = None
        self.rx_sh = self.rxbits = 0
        self.idx = 0
        self.byte_i = 0
        self.edges = []                 # (clock, level) of SCK transitions
        self.t = 0
        self.cs_frames = 0

    def _cur(self):
        return self.tx[self.byte_i] if self.byte_i < len(self.tx) else 0xFF

    def _present(self):
        b = (self._cur() >> (self.idx if self.lsb else 7 - self.idx)) & 1
        self.miso = b
        self.idx += 1
        if self.idx == 8:
            self.idx = 0
            self.byte_i += 1

    def feed(self, sck, mosi, cs):
        """returns miso level to drive (None = release)"""
        t, self.t = self.t, self.t + 1
        if self.cs_prev == 1 and cs == 0:
            self.cs_frames += 1
            self.rxbits = self.idx = 0
            self.byte_i = 0
            if sck != self.cpol:
                self.violations.append("SCK not idle at CS fall")
            if self.cpha == 0:
                self._present()
        elif cs == 0:
            if sck != self.sck_prev:
                self.edges.append((t, sck))
                rising = sck == 1
                sample_edge = rising == ((self.cpol ^ self.cpha) == 0)
                if sample_edge:
                    self.rx_sh = ((self.rx_sh >> 1) | (mosi << 7)) if self.lsb else (((self.rx_sh << 1) | mosi) & 0xFF)
                    self.rxbits += 1
                    if self.rxbits == 8:
                        self.rx_bytes.append(self.rx_sh)
                        self.rxbits = 0
                else:
                    self._present()
        if cs == 1:
            if self.cs_prev == 0 and self.rxbits:
                self.violations.append(f"CS rose mid-byte ({self.rxbits} bits)")
            self.miso = None
        self.cs_prev, self.sck_prev = cs, sck
        return self.miso

    def sck_periods(self):
        """clock counts between consecutive same-direction edges"""
        rises = [t for t, l in self.edges if l == 1]
        return [b - a for a, b in zip(rises, rises[1:])]


# ---------------------------------------------------------------------- I2C
class I2cSlave:
    """Standards-style I2C target, clocked once per chip clock.

    tick(sda, scl, scl_chip) -> (sda_pull_low, scl_pull_low)
      sda, scl : resolved bus levels   scl_chip : level the MASTER drives
    Supports: address match/NACK, write + read transfers, repeated START,
    STOP, clock stretching (after any falling edge, counted from the moment
    the master releases SCL), NACK of a chosen write byte, mid-read NACK.
    """

    def __init__(self, addr, read_data=(), stretch=0, rng=None, ack_addr=True,
                 nack_write_index=None):
        self.addr, self.read_data = addr, list(read_data)
        self.stretch_max, self.rng = stretch, rng
        self.ack_addr, self.nack_wi = ack_addr, nack_write_index
        self.sda_p = self.scl_p = 0
        self.psda = self.pscl = 1
        self.mode = "idle"            # idle | addr | wr | rd | ignore
        self.nbit = 0                 # 0..7 data bits, 8 = ack slot
        self.sh = 0
        self.acking = False           # currently driving/holding an ACK slot
        self.ack_val = False
        self.txns, self.cur = [], None
        self.starts = self.stops = 0
        self.rd_i = 0
        self.rd_byte = 0
        self.master_ack = False
        self.stretch_left = 0
        self.stretched = 0

    # ------------------------------------------------------------ helpers
    def _close(self):
        if self.cur is not None and self.cur not in self.txns:
            self.txns.append(self.cur)

    def _load_rd(self):
        self.rd_byte = self.read_data[self.rd_i] if self.rd_i < len(self.read_data) else 0xFF
        self.rd_i += 1
        self.cur["data"].append(self.rd_byte)
        self.nbit = 0
        self._drive_rd_bit()

    def _drive_rd_bit(self):
        self.sda_p = 0 if (self.rd_byte >> (7 - self.nbit)) & 1 else 1

    # --------------------------------------------------------------- tick
    def tick(self, sda, scl, scl_chip=1):
        if self.stretch_left > 0 and scl_chip == 1:
            self.stretch_left -= 1
            self.stretched += 1
            if self.stretch_left == 0:
                self.scl_p = 0
        if scl and self.pscl:
            if self.psda and not sda:                               # START
                self._close()
                self.starts += 1
                self.mode, self.nbit, self.sh, self.acking = "addr", 0, 0, False
                self.cur = None
                self.sda_p = 0
            elif not self.psda and sda:                             # STOP
                self._close()
                self.stops += 1
                self.mode, self.cur, self.sda_p = "idle", None, 0
        if scl and not self.pscl:
            self._rising(sda)
        elif not scl and self.pscl:
            self._falling()
        self.psda, self.pscl = sda, scl
        return self.sda_p, self.scl_p

    def _rising(self, sda):
        if self.mode in ("addr", "wr") and not self.acking:
            self.sh = ((self.sh << 1) | sda) & 0xFF
            self.nbit += 1
            if self.nbit == 8:
                self._byte_done()
        elif self.mode == "rd" and self.nbit == 8:
            self.master_ack = (sda == 0)

    def _byte_done(self):
        b, self.sh = self.sh, 0
        if self.mode == "addr":
            self.cur = dict(addr=b >> 1, rw=b & 1, data=[], nack=False)
            if (b >> 1) == self.addr and self.ack_addr:
                self.ack_val = True
                self.next_mode = "rd" if b & 1 else "wr"
            else:
                self.ack_val = False
                self.cur["nack"] = True
                self.next_mode = "ignore"
        else:                                                      # wr data
            self.cur["data"].append(b)
            idx = len(self.cur["data"]) - 1
            self.ack_val = not (self.nack_wi is not None and idx == self.nack_wi)
            if not self.ack_val:
                self.cur["nack"] = True
            self.next_mode = "wr" if self.ack_val else "ignore"

    def _falling(self):
        if self.stretch_max and self.rng and self.rng.random() < 0.4:
            self.stretch_left = self.rng.randint(1, self.stretch_max)
            self.scl_p = 1
        if self.mode in ("addr", "wr") and self.nbit == 8:
            if not self.acking:                      # 9th clock starts: drive ACK
                self.acking = True
                self.sda_p = 1 if self.ack_val else 0
            else:                                    # 9th clock over: release
                self.acking = False
                self.sda_p = 0
                self.mode = self.next_mode
                self.nbit = 0
                if self.mode == "rd":
                    self._load_rd()
        elif self.mode == "rd":
            if self.nbit == 8:                       # master ack slot over
                self.sda_p = 0
                if self.master_ack:
                    self._load_rd()
                else:
                    self.cur["nack"] = True
                    self.mode = "ignore"
            else:
                self.nbit += 1
                if self.nbit == 8:
                    self.sda_p = 0                   # release for master ack
                else:
                    self._drive_rd_bit()


# -------------------------------------------------------------- CRC helpers
def crc32_ref(data):
    return zlib.crc32(bytes(data)) & 0xFFFFFFFF


def crc16_usb(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def crc5_usb(bits11):
    """CRC5 over an 11-bit value sent LSB first (addr[6:0]+endp[3:0])."""
    crc = 0x1F
    for i in range(11):
        bit = (bits11 >> i) & 1
        top = (crc >> 4) & 1
        crc = (crc << 1) & 0x1F
        if top ^ bit:
            crc ^= 0x05
    return crc ^ 0x1F


def make_table(poly_reflected):
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ poly_reflected if c & 1 else c >> 1
        t.append(c)
    return t


# ------------------------------------------------------------------- USB-LS
class UsbLsDecoder:
    """Independent low-speed USB receiver model: finds SYNC, recovers bits at
    the nominal bit time, NRZI-decodes, removes stuffed zeros (flagging stuff
    errors), detects EOP (SE0 SE0 J) and checks the transition grid."""

    def __init__(self, bit_clocks, tol=1):
        self.bc, self.tol = bit_clocks, tol
        self.packets, self.errors = [], []
        self.t = 0
        self.state = "idle"
        self.prev = (0, 1)

    @staticmethod
    def _sym(dp, dm):
        return {(0, 1): "J", (1, 0): "K", (0, 0): "SE0"}.get((dp, dm), "SE1")

    def feed(self, dp, dm):
        t, self.t = self.t, self.t + 1
        sym = self._sym(dp, dm)
        if self.state == "idle":
            if sym == "K":
                self.t0, self.state, self.syms, self.edges = t, "rx", [], []
        if self.state == "rx":
            if (dp, dm) != self.prev:
                self.edges.append(t)
            n = len(self.syms)
            if t - self.t0 == n * self.bc + self.bc // 2:
                self.syms.append(sym)
                if len(self.syms) >= 2 and self.syms[-1] == "SE0" and self.syms[-2] == "SE0":
                    self.state = "eop_j"
        elif self.state == "eop_j":
            n = len(self.syms)
            if t - self.t0 == n * self.bc + self.bc // 2:
                self.syms.append(sym)
                self._decode()
                self.state = "idle"
        self.prev = (dp, dm)

    def _decode(self):
        s = self.syms
        if s[-1] != "J":
            self.errors.append("EOP not followed by J")
        data_syms = s[:-3]                         # strip SE0 SE0 J
        lvl_prev = "J"
        bits = []
        for x in data_syms:
            if x not in ("J", "K"):
                self.errors.append(f"bad symbol {x}")
                return
            bits.append(1 if x == lvl_prev else 0)
            lvl_prev = x
        out, ones, i = [], 0, 0
        while i < len(bits):
            b = bits[i]
            out.append(b)
            ones = ones + 1 if b else 0
            if ones == 6:
                i += 1
                if i < len(bits) and bits[i] != 0:
                    self.errors.append("bit stuff error")
                ones = 0
            i += 1
        data = [sum(bit << k for k, bit in enumerate(out[j:j + 8])) for j in range(0, len(out) - len(out) % 8, 8)]
        self.packets.append(dict(bytes=data, nbits=len(out), t0=self.t0))
        for e in self.edges:
            off = (e - self.t0) % self.bc
            if min(off, self.bc - off) > self.tol:
                self.errors.append(f"edge off bit grid by {off}")


# -------------------------------------------------------------- Manchester
class ManchesterDecoder:
    """10BASE-T style receiver model: half-bit sampling, validates the mandatory
    mid-cell transition of every bit, then bytes LSB first."""

    def __init__(self, half_clocks, tol=0):
        self.h, self.tol = half_clocks, tol
        self.frames, self.errors = [], []
        self.t, self.state, self.prev = 0, "idle", 1

    def feed(self, level):
        t, self.t = self.t, self.t + 1
        if self.state == "idle":
            if self.prev == 1 and level == 0:
                self.t0, self.state, self.hb, self.edges, self.last_edge = t, "rx", [], [], t
        if self.state == "rx":
            if level != self.prev:
                self.edges.append(t)
                self.last_edge = t
            if (t - self.t0) % self.h == self.h // 2 and (t - self.t0) // self.h == len(self.hb):
                self.hb.append(level)
            if t - self.last_edge > 4 * self.h:          # idle (TP_IDL) -> frame over
                self._decode()
                self.state = "idle"
        self.prev = level

    def _decode(self):
        hb = self.hb[: len(self.hb) - len(self.hb) % 2]
        bits = []
        for i in range(0, len(hb) - 1, 2):
            a, b = hb[i], hb[i + 1]
            if a == b:
                if i // 2 < 8 * 72:
                    self.errors.append(f"no mid-cell transition at bit {i // 2}")
                break
            bits.append(1 if (a, b) == (0, 1) else 0)
        data = [sum(bit << k for k, bit in enumerate(bits[j:j + 8])) for j in range(0, len(bits) - len(bits) % 8, 8)]
        for e in self.edges:
            off = (e - self.t0) % self.h
            if min(off, self.h - off) > self.tol:
                self.errors.append(f"edge off half-bit grid by {off}")
                break
        self.frames.append(dict(bytes=data, t0=self.t0))


# --------------------------------------------------------------------- PS/2
class Ps2Host:
    """PS/2 host receiver: samples DATA on every falling CLK edge, checks
    start=0, odd parity, stop=1, and that DATA is stable around the edge."""

    def __init__(self, min_clk_us=30, max_clk_us=50, clk_mhz=60):
        self.bits, self.frames, self.errors = [], [], []
        self.pclk, self.pdata, self.t = 1, 1, 0
        self.fall_t, self.rise_t = None, None
        self.lo = (min_clk_us * clk_mhz, max_clk_us * clk_mhz)
        self.hi = self.lo
        self.last_data_change = -10 ** 9

    def feed(self, clk, data):
        t, self.t = self.t, self.t + 1
        if data != self.pdata:
            self.last_data_change = t
            if self.pclk == 0 and self.bits:
                self.errors.append("DATA changed while CLK low")
        if self.pclk == 1 and clk == 0:                       # falling edge: sample
            if t - self.last_data_change < 20 and self.bits:
                self.errors.append("DATA setup time violated")
            self.bits.append(data)
            self.fall_t = t
            if self.rise_t is not None:
                hi = t - self.rise_t
                if not (self.hi[0] <= hi <= self.hi[1]):
                    self.errors.append(f"CLK high {hi / 60:.1f}us out of 30-50us")
        if self.pclk == 0 and clk == 1:
            self.rise_t = t
            lo = t - self.fall_t
            if not (self.lo[0] <= lo <= self.lo[1]):
                self.errors.append(f"CLK low {lo / 60:.1f}us out of 30-50us")
            if len(self.bits) == 11:
                b = self.bits
                val = sum(b[1 + i] << i for i in range(8))
                if b[0] != 0:
                    self.errors.append("bad start bit")
                if (sum(b[1:10]) % 2) != 1:
                    self.errors.append("parity not odd")
                if b[10] != 1:
                    self.errors.append("bad stop bit")
                self.frames.append(val)
                self.bits = []
        self.pclk, self.pdata = clk, data


# ----------------------------------------------------------------- NoC link
class NocConsumer:
    """4-phase valid/ready consumer.  Random ready latency; records the bit on
    DATA at the moment READY is asserted; flags DATA changing while VALID is
    high and READY low (protocol violation) and VALID dropping early."""

    def __init__(self, rng, max_delay=12):
        self.rng, self.max_delay = rng, max_delay
        self.bits, self.violations = [], []
        self.ready = 0
        self.delay = 0
        self.pv, self.pd = 0, 0
        self.state = "wait_valid"
        self.hs = 0

    def feed(self, valid, data):
        if self.state == "wait_valid":
            if valid:
                self.state, self.delay = "ack_delay", self.rng.randint(0, self.max_delay)
                self.latched = data
        elif self.state == "ack_delay":
            if not valid:
                self.violations.append("VALID dropped before READY")
                self.state = "wait_valid"
            elif data != self.latched:
                self.violations.append("DATA changed while VALID && !READY")
            elif self.delay == 0:
                self.ready = 1
                self.bits.append(data)
                self.state = "wait_drop"
            else:
                self.delay -= 1
        elif self.state == "wait_drop":
            if not valid:
                self.state, self.delay = "rtz_delay", self.rng.randint(0, self.max_delay)
        elif self.state == "rtz_delay":
            if self.delay == 0:
                self.ready = 0
                self.state = "wait_valid"
            else:
                self.delay -= 1
        self.pv, self.pd = valid, data
        return self.ready


def make_table16(poly_reflected):
    """Nibble table for the chip's CRC block: T[i] = 4 reflected shift steps."""
    t = []
    for i in range(16):
        c = i
        for _ in range(4):
            c = (c >> 1) ^ poly_reflected if c & 1 else c >> 1
        t.append(c)
    return t


# ---------------------------------------------------- SPI master (for slave DUT)
class SpiMasterModel:
    """Independent SPI master that drives a slave DUT.  tick(miso)->(sck,mosi,cs)."""

    def __init__(self, mode, half, tx, lsb=False):
        self.cpol, self.cpha, self.half, self.tx, self.lsb = mode >> 1 & 1, mode & 1, half, list(tx), lsb
        self.rx, self.done = [], False
        self.gen = self._run()
        self.line = next(self.gen)

    def tick(self, miso):
        try:
            self.line = self.gen.send(miso)
        except StopIteration:
            self.done = True
        return self.line

    def _run(self):
        cpol, cpha, h = self.cpol, self.cpha, self.half
        mosi, cs = 0, 1
        miso = yield (cpol, mosi, cs)
        for _ in range(2 * h):
            miso = yield (cpol, mosi, cs)
        cs = 0
        for _ in range(4 * h):
            miso = yield (cpol, mosi, cs)
        a_lvl = cpol ^ cpha
        for byte in self.tx:
            got = 0
            for k in range(8):
                bit = (byte >> (k if self.lsb else 7 - k)) & 1
                mosi = bit
                for _ in range(h):
                    last = miso
                    miso = yield (a_lvl, mosi, cs)
                last = miso
                got = ((got >> 1) | (last << 7)) if self.lsb else (((got << 1) | last) & 0xFF)
                for _ in range(h):
                    miso = yield (1 - a_lvl, mosi, cs)
            self.rx.append(got)
            for _ in range(h):
                miso = yield (cpol, mosi, cs)
        for _ in range(3 * h):
            miso = yield (cpol, mosi, cs)
        cs = 1
        for _ in range(4 * h):
            miso = yield (cpol, mosi, cs)


# --------------------------------------------------------------------- JTAG
class JtagTap:
    """IEEE 1149.1 TAP with 5-bit IR: IDCODE(0x01)=32-bit id, USER(0x10)=16-bit
    read/write register, BYPASS(0x1F)=1 bit.  feed(tck,tms,tdi)->tdo."""
    NEXT = {  # state: (tms0, tms1)
        "TLR": ("RTI", "TLR"), "RTI": ("RTI", "SELDR"),
        "SELDR": ("CAPDR", "SELIR"), "CAPDR": ("SHDR", "EX1DR"), "SHDR": ("SHDR", "EX1DR"),
        "EX1DR": ("PADR", "UPDR"), "PADR": ("PADR", "EX2DR"), "EX2DR": ("SHDR", "UPDR"),
        "UPDR": ("RTI", "SELDR"),
        "SELIR": ("CAPIR", "TLR"), "CAPIR": ("SHIR", "EX1IR"), "SHIR": ("SHIR", "EX1IR"),
        "EX1IR": ("PAIR", "UPIR"), "PAIR": ("PAIR", "EX2IR"), "EX2IR": ("SHIR", "UPIR"),
        "UPIR": ("RTI", "SELDR"),
    }

    def __init__(self, idcode=0x4BA00477):
        self.idcode, self.user = idcode, 0
        self.state, self.ptck = "TLR", 0
        self.ir = 0x01
        self.inst = 0x01
        self.dr, self.drlen = 0, 32
        self.trail = []

    @property
    def tdo(self):
        if self.state == "SHDR":
            return self.dr & 1
        if self.state == "SHIR":
            return self.ir & 1
        return 0

    def feed(self, tck, tms, tdi):
        if tck and not self.ptck:                                  # rising edge
            st = self.state
            if st == "CAPDR":
                if self.inst == 0x01:
                    self.dr, self.drlen = self.idcode, 32
                elif self.inst == 0x10:
                    self.dr, self.drlen = self.user, 16
                else:
                    self.dr, self.drlen = 0, 1
            elif st == "SHDR":
                self.dr = (self.dr >> 1) | (tdi << (self.drlen - 1))
            elif st == "CAPIR":
                self.ir = 0x01
            elif st == "SHIR":
                self.ir = (self.ir >> 1) | (tdi << 4)
            elif st == "UPIR":
                self.inst = self.ir
            elif st == "UPDR" and self.inst == 0x10:
                self.user = self.dr
            nxt = self.NEXT[st][1 if tms else 0]
            if nxt == "TLR":
                self.inst = self.ir = 0x01
            self.state = nxt
            self.trail.append(nxt)
        self.ptck = tck
        return self.tdo


# ------------------------------------------------------------------ 1-Wire
def crc8_maxim(data):
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8C if crc & 1 else crc >> 1
    return crc


class OneWireSlave:
    """Dallas-style 1-Wire device answering READ ROM (0x33).  60 clocks = 1 us."""
    US = 60

    def __init__(self, rom7):
        self.rom = list(rom7) + [crc8_maxim(rom7)]
        self.romsent = []
        self.pull = 0
        self.pline = 1
        self.t = 0
        self.t_fall = self.t_rise = 0
        self.mode = "idle"
        self.cmd_bits, self.cmds = [], []
        self.presence_at = None
        self.pres_end = None
        self.sample_at = None
        self.release_at = None
        self.tx_bits = []
        self.resets = 0
        self.in_presence = False

    def tick(self, line):
        t, self.t = self.t, self.t + 1
        us = self.US
        if line == 0 and self.pline == 1 and not self.pull:  # falling edge (not our own pulse)
            self.t_fall = t
            if self.mode == "cmd":
                self.sample_at = t + 30 * us
            elif self.mode == "rom":
                bit = self.tx_bits.pop(0) if self.tx_bits else 1
                self.romsent.append(bit)
                if bit == 0:
                    self.pull, self.release_at = 1, t + 30 * us
        if line == 1 and self.pline == 0:                    # rising edge
            low = t - self.t_fall
            if self.in_presence:                             # rise at the end of OUR presence pulse
                self.in_presence = False
            elif low >= 400 * us:                            # reset
                self.resets += 1
                self.mode, self.cmd_bits = "cmd", []
                self.presence_at = t + 30 * us
        self.pline = line
        if self.presence_at is not None and t >= self.presence_at:
            self.pull, self.pres_end, self.presence_at = 1, t + 120 * us, None
            self.in_presence = True
        if self.pres_end is not None and t >= self.pres_end:
            self.pull, self.pres_end = 0, None
        if self.release_at is not None and t >= self.release_at:
            self.pull, self.release_at = 0, None
        if self.sample_at is not None and t >= self.sample_at:
            self.sample_at = None
            self.cmd_bits.append(line)
            if len(self.cmd_bits) == 8:
                cmd = sum(b << i for i, b in enumerate(self.cmd_bits))
                self.cmds.append(cmd)
                self.cmd_bits = []
                if cmd == 0x33:
                    self.mode = "rom"
                    self.tx_bits = [(byte >> i) & 1 for byte in self.rom for i in range(8)]
                else:
                    self.mode = "idle"
        return self.pull


# ---------------------------------------------------------------------- CAN
class CanDecoder:
    """Bit-level CAN bus monitor (sample point 75%): hard sync on SOF, destuff,
    parse a standard data frame, check CRC-15 / delimiters, record the ACK slot."""

    def __init__(self, bit_clocks=60, sample_pct=75):
        self.n, self.sp = bit_clocks, bit_clocks * sample_pct // 100
        self.frames, self.errors = [], []
        self.t, self.prev, self.state = 0, 1, "idle"
        self.idle_run = 10 ** 6

    def feed(self, bus):
        t, self.t = self.t, self.t + 1
        if self.state == "idle":
            if bus == 0 and self.prev == 1 and self.idle_run >= 6 * self.n:
                self.state, self.t0, self.k = "body", t, 0
                self.d, self.tail, self.last, self.run, self.stuff_next, self.total = [], [], None, 0, False, None
            self.idle_run = self.idle_run + 1 if bus == 1 else 0
        if self.state != "idle" and t - self.t0 == self.k * self.n + self.sp:
            self.k += 1
            self._sample(bus)
        self.prev = bus

    def _sample(self, b):
        if self.state == "body":
            if self.stuff_next:
                if b == self.last:
                    self.errors.append("stuff error")
                    self.state, self.idle_run = "idle", 0
                    return
                self.last, self.run, self.stuff_next = b, 1, False
                if self.total and len(self.d) == self.total:
                    self.state = "tail"
                return
            self.d.append(b)
            self.run = self.run + 1 if b == self.last else 1
            self.last = b
            if self.run == 5:
                self.stuff_next = True
            if len(self.d) >= 14:
                hdr = 39 if self.d[13] else 19
                if len(self.d) == hdr:
                    dlc = sum(self.d[hdr - 4 + i] << (3 - i) for i in range(4))
                    self.total = hdr + 8 * min(dlc, 8) + 15
            if self.total and len(self.d) == self.total and not self.stuff_next:
                self.state = "tail"
        elif self.state == "tail":
            self.tail.append(b)
            if len(self.tail) == 10:
                self._finish()

    def _finish(self):
        from protocols import can_crc15
        d, tail = self.d, self.tail
        ext = bool(d[13])
        hdr = 39 if ext else 19
        dlc = sum(d[hdr - 4 + i] << (3 - i) for i in range(4))
        nb = hdr + 8 * min(dlc, 8)
        crc_rx = sum(d[nb + i] << (14 - i) for i in range(15))
        ident = sum(d[1 + i] << (10 - i) for i in range(11))
        if ext:
            ident = (ident << 18) | sum(d[14 + i] << (17 - i) for i in range(18))
        data = [sum(d[hdr + 8 * j + i] << (7 - i) for i in range(8)) for j in range(min(dlc, 8))]
        self.frames.append(dict(id=ident, ext=ext, data=data, crc_ok=(can_crc15(d[:nb]) == crc_rx),
                                acked=(tail[1] == 0), delim_ok=(tail[0] == 1 and tail[2] == 1),
                                eof_ok=all(x == 1 for x in tail[3:]), t0=self.t0))
        self.state, self.idle_run = "idle", 0


class CanNode:
    """A second CAN node: starts its frame at the SOF it sees on the bus
    (lock-step), performs bitwise arbitration, optionally ACKs a frame
    (dominant ACK slot at bit index `ack_bit`) or forces a dominant bit."""

    def __init__(self, bit_clocks=60, sample_pct=75, frame=None, ack_bit=None, force_bit=None, arb_bits=13):
        self.arb_bits = arb_bits
        self.n, self.sp = bit_clocks, bit_clocks * sample_pct // 100
        self.frame, self.ack_bit, self.force_bit = frame, ack_bit, force_bit
        self.t, self.t0, self.lost, self.prev = 0, None, False, 1
        self.tx = 1
        self.armed = True

    def tick(self, bus):
        t, self.t = self.t, self.t + 1
        if self.t0 is None and bus == 0 and self.prev == 1:
            self.t0 = t
        self.prev = bus
        self.tx = 1
        if self.t0 is None:
            return 1
        k, off = divmod(t - self.t0, self.n)
        if self.frame is not None and not self.lost and k < len(self.frame):
            self.tx = self.frame[k]
            if off == self.sp and k < self.arb_bits and self.tx == 1 and bus == 0:    # arbitration field
                self.lost = True
        if self.lost:
            self.tx = 1
        if self.ack_bit is not None and k == self.ack_bit:
            self.tx = 0
        if self.force_bit is not None and k == self.force_bit:
            self.tx = 0
        return self.tx


# ---------------------------------------------------------------------- SWD
def parity32(v):
    return bin(v & 0xFFFFFFFF).count("1") & 1


class SwdTarget:
    """Independent SWD debug-port model.  Both sides sample SWDIO on SWCLK
    rising edges; the target changes its output right after a rising edge.
    Needs a line reset (>=50 ones) then idle zeros before a request (the
    JTAG-to-SWD switch sequence is not modelled).  Registers: DP IDCODE
    (A=0, read), CTRL/STAT (A=1, r/w), SELECT (A=2, w).  ACK replies can be
    scripted (OK/WAIT/FAULT); request and data parity are checked."""
    OK, WAIT, FAULT = 0b001, 0b010, 0b100

    def __init__(self, idcode=0x2BA01477, ack_script=None, require_switch=False):
        self.require_switch, self.switched, self.hist = require_switch, False, []
        self.id, self.ctrl, self.select = idcode, 0, 0
        self.ack_script = list(ack_script or [])
        self.pclk, self.ones, self.synced = 0, 0, False
        self.drive = None
        self.state, self.bits = "cool", []
        self.errors, self.log, self.line_resets = [], [], 0

    def feed(self, swclk, swdio):
        if swclk and not self.pclk:
            self._edge(swdio)
        self.pclk = swclk
        return self.drive            # None = released, 0/1 = driven

    def _edge(self, d):
        st = self.state
        if st in ("cool", "ready"):
            self.hist = (self.hist + [d])[-66:]
            self.ones = self.ones + 1 if d else 0
            if self.require_switch and len(self.hist) == 66 and not self.switched:
                sw = [(0xE79E >> i) & 1 for i in range(16)]
                if all(self.hist[:50]) and self.hist[50:] == sw:
                    self.switched = True              # JTAG-to-SWD switch sequence seen
                    self.synced = False
                    self.ones = 0
            if self.ones == 50 and (self.switched or not self.require_switch):
                self.synced = True
                self.line_resets += 1
            if d == 0 and self.synced:
                self.state = "ready"
            elif d == 1 and st == "ready":
                self.state, self.bits = "req", [1]
        elif st == "req":
            self.bits.append(d)
            if len(self.bits) == 8:
                b = self.bits
                if (b[1] + b[2] + b[3] + b[4] + b[5]) & 1 or b[6] != 0 or b[7] != 1:
                    self.errors.append("bad request parity/stop/park")
                self.apndp, self.rnw, self.addr = b[1], b[2], b[3] | (b[4] << 1)
                self.ack = self.ack_script.pop(0) if self.ack_script else self.OK
                self.state = "turn1"
        elif st == "turn1":                      # turnaround clock; ACK0 driven after this edge
            self.ackbits = [(self.ack >> i) & 1 for i in range(3)]
            self.drive, self.state, self.k = self.ackbits[0], "ack", 1
        elif st == "ack":
            if self.k < 3:
                self.drive = self.ackbits[self.k]
                self.k += 1
            elif self.ack == self.OK and self.rnw:
                v = {0: self.id, 1: self.ctrl}.get(self.addr, 0)
                self.log.append(("R", self.apndp, self.addr, v))
                self.dbits = [(v >> i) & 1 for i in range(32)] + [parity32(v)]
                self.drive, self.state, self.k = self.dbits[0], "rdata", 1
            elif self.ack == self.OK:
                self.drive, self.state = None, "turn2"
            else:
                self.drive, self.state, self.ones = None, "cool", 0
        elif st == "rdata":
            if self.k < 33:
                self.drive = self.dbits[self.k]
                self.k += 1
            else:
                self.drive, self.state, self.ones = None, "cool", 0
        elif st == "turn2":
            self.state, self.dbits = "wdata", []
        elif st == "wdata":
            self.dbits.append(d)
            if len(self.dbits) == 33:
                v = sum(b << i for i, b in enumerate(self.dbits[:32]))
                if parity32(v) != self.dbits[32]:
                    self.errors.append("write data parity error")
                else:
                    if self.addr == 1:
                        self.ctrl = v
                    elif self.addr == 2:
                        self.select = v
                    self.log.append(("W", self.apndp, self.addr, v))
                self.state, self.ones = "cool", 0


# ------------------------------------------------------------ dual / quad SPI
class QspiSlave:
    """Dual/quad SPI slave (mode 0 timing).  mode 'write': samples IO[0..w-1] on
    every SCK rising edge (MSB group first).  mode 'read': drives IO groups from
    `tx` bytes, presenting the next group on every falling edge (first group when
    CS falls).  feed(sck, cs, io_value) -> drive value (None = released)."""

    def __init__(self, width, mode, tx=()):
        self.w, self.mode, self.tx = width, mode, list(tx)
        self.rx, self.cur, self.nb = [], 0, 0
        self.psck, self.pcs = 0, 1
        self.gidx = 0
        self.drive = None
        self.edges = []
        self.t = 0
        self.cs_frames = 0

    def _present(self):
        n = 8 // self.w
        byte = self.tx[self.gidx // n] if self.gidx // n < len(self.tx) else 0xFF
        k = self.gidx % n
        self.drive = (byte >> (8 - self.w * (k + 1))) & ((1 << self.w) - 1)
        self.gidx += 1

    def feed(self, sck, cs, io):
        t, self.t = self.t, self.t + 1
        if self.pcs == 1 and cs == 0:
            self.cs_frames += 1
            self.gidx, self.cur, self.nb = 0, 0, 0
            if self.mode == "read":
                self._present()
        if cs == 0 and sck != self.psck:
            self.edges.append((t, sck))
            if sck == 1 and self.mode == "write":
                self.cur = (self.cur << self.w) | (io & ((1 << self.w) - 1))
                self.nb += self.w
                if self.nb == 8:
                    self.rx.append(self.cur)
                    self.cur, self.nb = 0, 0
            if sck == 0 and self.mode == "read":
                self._present()
        if cs == 1:
            self.drive = None
        self.psck, self.pcs = sck, cs
        return self.drive


# ----------------------------------------------------------------------- I2S
class I2sReceiver:
    """Checks an I2S master transmitter: decodes 16-bit L/R words and verifies
    WS timing (changes one BCLK before the MSB) and a regular BCLK."""

    def __init__(self, bits=16):
        self.bits = bits
        self.pb, self.pws = 1, 1           # idle lines are pulled up: no phantom edge at t=0
        self.cur, self.words, self.errors = [], [], []
        self.rises = []
        self.t = 0
        self.started = False

    def feed(self, bclk, ws, sd):
        t, self.t = self.t, self.t + 1
        if bclk and not self.pb:
            self.rises.append(t)
            if ws != self.pws:                       # this edge samples the LSB of the previous word
                if self.started and len(self.cur) + 1 == self.bits:
                    word = sum(b << (self.bits - 1 - i) for i, b in enumerate(self.cur + [sd]))
                    self.words.append(("L" if self.pws == 0 else "R", word))
                elif self.started:
                    self.errors.append(f"word of {len(self.cur) + 1} bits")
                self.started = True
                self.cur = []
            else:
                self.cur.append(sd)
                if len(self.cur) > self.bits:
                    self.errors.append("WS did not change for more than one word")
                    self.cur = self.cur[-self.bits:]
            self.pws = ws
        self.pb = bclk

    def periods(self):
        return sorted(set(b - a for a, b in zip(self.rises, self.rises[1:])))


class I2sCodecTx:
    """I2S transmitter (codec) following the chip's BCLK/WS: once WS has changed
    (while BCLK is low, i.e. 'at the last falling edge') it drives one bit per
    falling edge, MSB first on the NEXT falling edge; every later WS change must
    coincide with a word's LSB edge."""

    def __init__(self, samples, bits=16):
        self.bits, self.samples = bits, list(samples)       # L R L R ... 16-bit values
        self.pb, self.lws, self.fws = 1, None, None
        self.k, self.si, self.cur, self.sd, self.errors = None, 0, 0, 1, []

    def feed(self, bclk, ws):
        fell = self.pb and not bclk
        wchg = self.lws is not None and ws != self.lws
        self.lws = ws
        if self.k is None:
            if wchg and bclk == 0:
                self.k = 1                                  # MSB on the next falling edge
                fell = False
                self.fws = ws
        if fell and self.k is not None:
            changed = ws != self.fws
            if self.k == 1:
                self.cur = self.samples[self.si] if self.si < len(self.samples) else 0
                self.si += 1
            self.sd = (self.cur >> (self.bits - self.k)) & 1
            if changed != (self.k == self.bits):
                self.errors.append(f"WS change misplaced at bit {self.k}")
            self.k = 1 if self.k == self.bits else self.k + 1
            self.fws = ws
        self.pb = bclk
        return self.sd


# ------------------------------------------------------------- I2C controller
class I2cMasterModel:
    """I2C controller driving a TARGET DUT.  ops: ('start'), ('rstart'), ('write', b),
    ('read', ack), ('stop').  tick(sda, scl) -> (sda_pull_low, scl_pull_low).
    Results: .acks (True = ACK) per written byte, .reads per read byte."""

    def __init__(self, ops, q=10):
        self.ops, self.q = list(ops), q
        self.acks, self.reads, self.done = [], [], False
        self.gen = self._run()
        self.out = next(self.gen)

    def tick(self, sda, scl):
        try:
            self.out = self.gen.send((sda, scl))
        except StopIteration:
            self.done = True
        return self.out

    def _hold(self, n, sda_p, scl_p):
        for _ in range(n):
            self.lines = yield (sda_p, scl_p)

    def _wait_scl_high(self, sda_p):
        while True:
            self.lines = yield (sda_p, 0)
            if self.lines[1] == 1:
                return

    def _run(self):
        q = self.q
        self.lines = yield (0, 0)
        for _ in range(8 * q):
            self.lines = yield (0, 0)
        for op in self.ops:
            kind = op[0]
            if kind in ("start", "rstart"):
                yield from self._hold(q, 0, 0)               # SDA released, SCL released (high)
                yield from self._wait_scl_high(0)
                yield from self._hold(q, 0, 0)
                yield from self._hold(q, 1, 0)               # SDA falls while SCL high = START
                yield from self._hold(q, 1, 1)               # SCL low
            elif kind == "write":
                byte = op[1]
                for i in range(7, -1, -1):
                    sda_p = 0 if (byte >> i) & 1 else 1
                    yield from self._hold(q, sda_p, 1)
                    yield from self._wait_scl_high(sda_p)
                    yield from self._hold(2 * q, sda_p, 0)
                    yield from self._hold(q, sda_p, 1)
                yield from self._hold(q, 0, 1)                # release SDA for the ACK
                yield from self._wait_scl_high(0)
                yield from self._hold(q, 0, 0)
                self.acks.append(self.lines[0] == 0)
                yield from self._hold(q, 0, 0)
                yield from self._hold(q, 0, 1)
            elif kind == "read":
                val = 0
                for i in range(8):
                    yield from self._hold(q, 0, 1)
                    yield from self._wait_scl_high(0)
                    yield from self._hold(q, 0, 0)
                    val = (val << 1) | self.lines[0]
                    yield from self._hold(q, 0, 0)
                    yield from self._hold(q, 0, 1)
                self.reads.append(val)
                sda_p = 1 if op[1] else 0                     # ACK = pull low
                yield from self._hold(q, sda_p, 1)
                yield from self._wait_scl_high(sda_p)
                yield from self._hold(2 * q, sda_p, 0)
                yield from self._hold(q, sda_p, 1)
            elif kind == "stop":
                yield from self._hold(q, 1, 1)                # SDA low, SCL low
                yield from self._wait_scl_high(1)
                yield from self._hold(q, 1, 0)
                yield from self._hold(q, 0, 0)                # SDA rises while SCL high = STOP
                yield from self._hold(2 * q, 0, 0)
        while True:
            self.lines = yield (0, 0)
