"""Host-side protocol encoders: what the SERV firmware (or the attached MCU)
does before handing bytes to a lane.  Pure Python, no hardware knowledge."""


def bits_lsb(data):
    return [(b >> i) & 1 for b in data for i in range(8)]


def pack_lsb(bits):
    """bits -> (list of full bytes, tail_bit_count, tail_byte)"""
    full = [sum(bit << i for i, bit in enumerate(bits[k:k + 8]))
            for k in range(0, len(bits) - len(bits) % 8, 8)]
    r = len(bits) % 8
    tail = sum(bit << i for i, bit in enumerate(bits[len(bits) - r:])) if r else 0
    return full, r, tail


# ------------------------------------------------------------------- USB-LS
def usb_stuff(bits):
    out, ones = [], 0
    for b in bits:
        out.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            out.append(0)
            ones = 0
    return out


def usb_nrzi(bits, start_level=0):
    """bit 0 = toggle, bit 1 = hold.  Line level 1 = K, 0 = J (idle J)."""
    lvl, out = start_level, []
    for b in bits:
        if b == 0:
            lvl ^= 1
        out.append(lvl)
    return out


def usb_packet_levels(pid_and_fields):
    """SYNC (0x80) + the given bytes, stuffed + NRZI-encoded, as line levels."""
    raw = bits_lsb([0x80] + list(pid_and_fields))
    return usb_nrzi(usb_stuff(raw))


def usb_pid_byte(pid4):
    return pid4 | ((~pid4 & 0xF) << 4)


# --------------------------------------------------------------- Manchester
def manchester_halfbits(data):
    """IEEE 802.3: bit 1 = low->high, bit 0 = high->low; data LSB first.
    Returns the half-bit line levels."""
    hb = []
    for b in bits_lsb(data):
        hb += [0, 1] if b else [1, 0]
    return hb


def eth_frame(dst, src, ethertype, payload, crc32):
    body = list(dst) + list(src) + [ethertype >> 8, ethertype & 0xFF] + list(payload)
    while len(body) < 60:                      # pad to the 64-byte minimum (incl. FCS)
        body.append(0)
    fcs = crc32(body)
    return [0x55] * 7 + [0xD5] + body + [fcs & 0xFF, fcs >> 8 & 0xFF, fcs >> 16 & 0xFF, fcs >> 24 & 0xFF]


# ---------------------------------------------------------------------- CAN
def can_crc15(bits):
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    return crc


def can_stuff(bits):
    out, run, last = [], 0, None
    for b in bits:
        out.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            out.append(1 - b)
            last, run = 1 - b, 1
    return out


def can_frame_bits(ident, data, rtr=0, ext=False):
    """SOF .. CRC (unstuffed) for a standard (11-bit) or extended (29-bit) data frame."""
    if ext:
        bits = [0] + [(ident >> i) & 1 for i in range(28, 17, -1)] + [1, 1]          # base id, SRR, IDE
        bits += [(ident >> i) & 1 for i in range(17, -1, -1)] + [rtr, 0, 0]          # ext id, RTR, r1, r0
    else:
        bits = [0] + [(ident >> i) & 1 for i in range(10, -1, -1)] + [rtr, 0, 0]
    bits += [(len(data) >> i) & 1 for i in (3, 2, 1, 0)]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    crc = can_crc15(bits)
    return bits + [(crc >> i) & 1 for i in range(14, -1, -1)]


def can_tx_stream(ident, data, ext=False):
    """-> (fifo_bytes, stuffed_bits).  Front-pads with recessive bits to whole
    bytes; the final byte is the unchecked tail (0xFF)."""
    st = can_stuff(can_frame_bits(ident, data, ext=ext))
    pad = [1] * ((-len(st)) % 8)
    full, r, _ = pack_lsb(pad + st)
    assert r == 0
    return full + [0xFF], st


# ---------------------------------------------------------------------- SWD
def swd_request(apndp, rnw, addr23):
    """8-bit request packet as a byte (LSB first on the wire): start, APnDP,
    RnW, A[2], A[3], parity, stop(0), park(1)."""
    a2, a3 = addr23 & 1, (addr23 >> 1) & 1
    par = (apndp + rnw + a2 + a3) & 1
    bits = [1, apndp, rnw, a2, a3, par, 0, 1]
    return sum(b << i for i, b in enumerate(bits))


def parity32(v):
    return bin(v & 0xFFFFFFFF).count("1") & 1


def swd_write_bytes(value):
    b = [(value >> (8 * i)) & 0xFF for i in range(4)]
    return b + [parity32(value)]               # 5th byte: parity bit then zeros


def can_decode_raw(raw):
    """Software CAN receiver for a raw sampled bit stream (SOF first): destuff,
    parse std/ext data frame, check CRC-15.  -> dict or None."""
    d, run, last, i = [], 0, None, 0
    total = None
    while i < len(raw):
        b = raw[i]
        i += 1
        d.append(b)
        run = run + 1 if b == last else 1
        last = b
        if len(d) == 14:
            hdr = 39 if d[13] else 19
        if len(d) >= 14:
            hdr = 39 if d[13] else 19
            if len(d) == hdr:
                dlc = sum(d[hdr - 4 + k] << (3 - k) for k in range(4))
                total = hdr + 8 * min(dlc, 8) + 15
        if total is not None and len(d) == total:
            break
        if run == 5:
            if i >= len(raw) or raw[i] == b:
                return None
            last, run = raw[i], 1
            i += 1
    else:
        return None
    ext = bool(d[13])
    hdr = 39 if ext else 19
    dlc = sum(d[hdr - 4 + k] << (3 - k) for k in range(4))
    nb = hdr + 8 * min(dlc, 8)
    crc_rx = sum(d[nb + k] << (14 - k) for k in range(15))
    if ext:
        ident = sum(d[1 + k] << (28 - k) for k in range(11)) | sum(d[14 + k] << (17 - k) for k in range(18))
    else:
        ident = sum(d[1 + k] << (10 - k) for k in range(11))
    data = [sum(d[hdr + 8 * j + k] << (7 - k) for k in range(8)) for j in range(min(dlc, 8))]
    return dict(id=ident, ext=ext, data=data, crc_ok=can_crc15(d[:nb]) == crc_rx)
