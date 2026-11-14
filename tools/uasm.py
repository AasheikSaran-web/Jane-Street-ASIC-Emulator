#!/usr/bin/env python3
"""uasm - assembler / disassembler for the horizontal-microcode lane.

Source syntax (one step per line, ';' starts a comment):

    .cfg tick_div=521 data_pin=0 sample_pin=0 par_odd=0 od_data=0 idle=0x11
    label:  p0=H p1=Z pop iload=8 hold=1 cond=iter_nz goto=label

Step fields
    p0..p3 = H | L | Z | K     drive high / drive low / release / keep previous
    shift        TX: shift the data pin from the TX shifter at step start
    sample       RX: shift the sample pin in at step end
    msb          shift MSB first (default LSB first)
    hold=N       keep the step N lane ticks (1..255); default 1 clock
    iload=N      iter <= N (0..15)                [cannot be combined with hold]
    idec         iter <= iter-1
    ps           parity slot (ITER_LOAD+ITER_DEC): drive parity / fold sample
    pop / push   TX FIFO -> shifter at start / shifter -> RX FIFO at end
    cond=NAME    never always iter_nz iter_z hi0..hi3 lo0..lo3 txf_ne
                 mismatch par halt        (default: never = fall through)
    goto=label   branch target when the condition is true
"""
import re
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from lane_model import (COND_ALWAYS, COND_HALT, COND_ITER_NZ, COND_ITER_Z,  # noqa: E402
                        COND_MISMATCH, COND_NEVER, COND_PAR, COND_TXF_NE)

COND = {"never": COND_NEVER, "always": COND_ALWAYS, "iter_nz": COND_ITER_NZ,
        "iter_z": COND_ITER_Z, "txf_ne": COND_TXF_NE, "mismatch": COND_MISMATCH,
        "par": COND_PAR, "halt": COND_HALT}
for i in range(4):
    COND[f"hi{i}"] = 4 + i
    COND[f"lo{i}"] = 8 + i
COND_NAMES = {v: k for k, v in COND.items()}


class AsmError(Exception):
    pass


class Program:
    def __init__(self, words, cfg, labels, source):
        self.words, self.cfg, self.labels, self.source = words, cfg, labels, source

    def __len__(self):
        return len(self.words)

    def config_writes(self):
        """(register index, value) pairs for the lane CSRs implied by .cfg."""
        c = self.cfg
        cfgv = (c.get("data_pin", 0) | c.get("sample_pin", 0) << 2 | c.get("comp_pin", 0) << 4 |
                c.get("comp_en", 0) << 6 | c.get("par_odd", 0) << 7 | c.get("od_data", 0) << 8)
        return [(1, c.get("tick_div", 1)), (2, cfgv), (3, c.get("idle", 0))]


def assemble(text):
    cfg, steps, labels = {}, [], {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";")[0].strip()
        if not line:
            continue
        if line.startswith(".cfg"):
            for kv in line.split()[1:]:
                k, v = kv.split("=")
                cfg[k] = int(v, 0)
            continue
        m = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
        if m:
            labels[m.group(1)] = len(steps)
            line = m.group(2)
        steps.append((lineno, line))
    if len(steps) > 16:
        raise AsmError(f"program has {len(steps)} steps, lane holds 16")
    words = []
    for lineno, line in steps:
        w = 0
        out = oe = 0
        imm = 0
        has_hold = has_iload = False
        for tok in line.split():
            key, _, val = tok.partition("=")
            try:
                if re.fullmatch(r"p[0-3]", key):
                    i = int(key[1])
                    if val == "H":
                        out |= 1 << i
                        oe |= 1 << i
                    elif val == "L":
                        oe |= 1 << i
                    elif val == "Z":
                        pass
                    elif val == "K":
                        out |= 1 << i
                    else:
                        raise AsmError(f"bad pin value {val}")
                elif key == "shift":
                    w |= 1 << 8
                elif key == "msb":
                    w |= 1 << 9
                elif key == "sample":
                    w |= 1 << 10
                elif key == "hold":
                    n = int(val, 0)
                    if not 1 <= n <= 255:
                        raise AsmError("hold must be 1..255")
                    w |= 1 << 11
                    imm, has_hold = n, True
                elif key == "iload":
                    n = int(val, 0)
                    if not 0 <= n <= 15:
                        raise AsmError("iload must be 0..15")
                    w |= 1 << 12
                    imm, has_iload = n, True
                elif key == "idec":
                    w |= 1 << 13
                elif key == "ps":
                    w |= (1 << 12) | (1 << 13)
                elif key == "pop":
                    w |= 1 << 30
                elif key == "push":
                    w |= 1 << 31
                elif key == "cond":
                    w |= COND[val] << 14
                elif key == "goto":
                    pass  # resolved in the second pass
                else:
                    raise AsmError(f"unknown token {tok}")
            except (KeyError, ValueError) as e:
                raise AsmError(f"line {lineno}: bad token {tok!r}: {e}")
            except AsmError as e:
                raise AsmError(f"line {lineno}: {e}")
        if has_hold and has_iload:
            raise AsmError(f"line {lineno}: hold and iload share IMM; use a 1-cycle pre-step")
        w |= out | (oe << 4) | (imm << 22)
        words.append(w)
    # second pass: branch targets
    for idx, (lineno, line) in enumerate(steps):
        m = re.search(r"goto=(\w+)", line)
        if m:
            if m.group(1) not in labels:
                raise AsmError(f"line {lineno}: unknown label {m.group(1)}")
            words[idx] |= labels[m.group(1)] << 18
    return Program(words, cfg, labels, text)


def disassemble(word):
    out = word & 0xF
    oe = (word >> 4) & 0xF
    toks = []
    for i in range(4):
        o, e = (out >> i) & 1, (oe >> i) & 1
        toks.append(f"p{i}=" + ("H" if o and e else "L" if e else "K" if o else "Z"))
    if word >> 8 & 1: toks.append("shift")
    if word >> 9 & 1: toks.append("msb")
    if word >> 10 & 1: toks.append("sample")
    imm = word >> 22 & 0xFF
    il, idc = word >> 12 & 1, word >> 13 & 1
    if word >> 11 & 1: toks.append(f"hold={imm}")
    if il and idc: toks.append("ps")
    else:
        if il: toks.append(f"iload={imm & 15}")
        if idc: toks.append("idec")
    if word >> 30 & 1: toks.append("pop")
    if word >> 31 & 1: toks.append("push")
    c = word >> 14 & 0xF
    if c: toks.append(f"cond={COND_NAMES[c]}")
    if c and c != COND_HALT: toks.append(f"goto={word >> 18 & 0xF}")
    return " ".join(toks)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: uasm.py prog.asm   (prints words)")
    prog = assemble(open(sys.argv[1]).read())
    print("; cfg:", prog.cfg)
    for i, w in enumerate(prog.words):
        print(f"{i:2d}: {w:08x}   {disassemble(w)}")
