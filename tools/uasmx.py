#!/usr/bin/env python3
"""uasmx - assembler for the WIDE lane (lanex): 8 pins, 32 steps, 48-bit words.

    .cfg tick_div=1 data_base=2 sample_base=2 od_data=0 idle_out=0x01 idle_oe=0xFF const=0xA0
    label: p0=H p1=Z .. p7=K shift msb sample w2|w4 hold=N iload=N idec cap
           pop|ldc|ones push evclr=ev0+ev1 cond=NAME goto=label
cond: never always iter_nz iter_z hi0..hi7 lo0..lo7 txf_ne mismatch ev0 ev1 nev0 nev1
      halt   (ev0/ev1 = programmable edge-detector flags, configured with .cfg evN_*)          (see docs/lanex_spec.md)
"""
import re
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import lanex_model as M  # noqa: E402

COND = {"never": 0, "always": 1, "iter_nz": 2, "iter_z": 3, "txf_ne": 20, "mismatch": 21,
        "ev0": 22, "ev1": 23, "nev0": 24, "nev1": 25, "halt": 31}
for i in range(8):
    COND[f"hi{i}"] = 4 + i
    COND[f"lo{i}"] = 12 + i


class AsmError(Exception):
    pass


class Program:
    def __init__(self, words, cfg, labels):
        self.words, self.cfg, self.labels = words, cfg, labels

    def __len__(self):
        return len(self.words)

    def config_writes(self):
        c = self.cfg
        pincfg = c.get("data_base", 0) | c.get("sample_base", 0) << 3 | c.get("od_data", 0) << 6
        return [(1, c.get("tick_div", 1)), (2, pincfg),
                (3, c.get("idle_out", 0) | c.get("idle_oe", 0) << 8), (5, c.get("const", 0)),
                (8, self._ev(0)), (9, self._ev(1))]

    def _ev(self, n):
        c = self.cfg
        k = f"ev{n}_"
        return (c.get(k + "pin", 0) | c.get(k + "edge", 0) << 3 | c.get(k + "qual", 0) << 5 |
                c.get(k + "qpin", 0) << 6 | c.get(k + "qlevel", 0) << 9)


def assemble(text):
    cfg, steps, labels = {}, [], {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";")[0].strip()
        if not line:
            continue
        if line.startswith(".cfg"):
            for kv in line.split()[1:]:
                k, v = kv.split("=")
                cfg[k] = {"rise": 1, "fall": 2, "any": 3}.get(v) or int(v, 0)
            continue
        m = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
        if m:
            labels[m.group(1)] = len(steps)
            line = m.group(2)
        steps.append((lineno, line))
    if len(steps) > 32:
        raise AsmError(f"{len(steps)} steps, lanex holds 32")
    words = []
    for lineno, line in steps:
        w = out = oe = imm = 0
        has_hold = has_iload = False
        for tok in line.split():
            key, _, val = tok.partition("=")
            try:
                if re.fullmatch(r"p[0-7]", key):
                    i = int(key[1])
                    if val == "H": out |= 1 << i; oe |= 1 << i
                    elif val == "L": oe |= 1 << i
                    elif val == "K": out |= 1 << i
                    elif val != "Z": raise AsmError(f"bad pin value {val}")
                elif key == "shift": w |= 1 << 16
                elif key == "msb": w |= 1 << 17
                elif key == "sample": w |= 1 << 18
                elif key == "hold":
                    n = int(val, 0)
                    if not 1 <= n <= 255: raise AsmError("hold 1..255")
                    w |= 1 << 19; imm, has_hold = n, True
                elif key == "iload":
                    n = int(val, 0)
                    if not 0 <= n <= 31: raise AsmError("iload 0..31")
                    w |= 1 << 20
                    if has_hold and imm != n: raise AsmError("hold and iload share IMM")
                    imm, has_iload = n, True
                elif key == "idec": w |= 1 << 21
                elif key == "cap": w |= 1 << 47
                elif key == "w2": w |= 1 << 43
                elif key == "w4": w |= 2 << 43
                elif key == "pop": w |= 1 << 40
                elif key == "ldc": w |= 2 << 40
                elif key == "ones": w |= 3 << 40
                elif key == "push": w |= 1 << 42
                elif key == "evclr":
                    for part in val.split("+"):
                        w |= {"ev0": 1, "ev1": 2}[part] << 45
                elif key == "cond": w |= COND[val] << 22
                elif key == "goto": pass
                else: raise AsmError(f"unknown token {tok}")
            except (KeyError, ValueError) as e:
                raise AsmError(f"line {lineno}: bad token {tok!r}: {e}")
            except AsmError as e:
                raise AsmError(f"line {lineno}: {e}")
        if has_hold and has_iload:
            n_h = imm
            # equal values are fine (checked above when iload came second); hold-after-iload check:
        w |= out | oe << 8 | imm << 32
        words.append(w)
    for idx, (lineno, line) in enumerate(steps):
        m = re.search(r"goto=(\w+)", line)
        if m:
            if m.group(1) not in labels:
                raise AsmError(f"line {lineno}: unknown label {m.group(1)}")
            words[idx] |= labels[m.group(1)] << 27
    return Program(words, cfg, labels)


def disassemble(w):
    toks = []
    out, oe = M.fld(w, M.F_PIN_OUT), M.fld(w, M.F_PIN_OE)
    for i in range(8):
        o, e = out >> i & 1, oe >> i & 1
        if o or e:
            toks.append(f"p{i}=" + ("H" if o and e else "L" if e else "K"))
    for name, f in (("shift", M.F_SHIFT), ("msb", M.F_DIR), ("sample", M.F_SAMP), ("idec", M.F_IDEC), ("push", M.F_PUSH)):
        if M.fld(w, f): toks.append(name)
    imm = M.fld(w, M.F_IMM)
    if M.fld(w, M.F_HOLD): toks.append(f"hold={imm}")
    if M.fld(w, M.F_ILOAD): toks.append(f"iload={imm & 31}")
    toks += [("", "pop", "ldc", "ones")[M.fld(w, M.F_TXSRC)]] if M.fld(w, M.F_TXSRC) else []
    wd = M.fld(w, M.F_WIDTH)
    if wd == 1: toks.append("w2")
    if wd == 2: toks.append("w4")
    c = M.fld(w, M.F_COND)
    names = {v: k for k, v in COND.items()}
    if c: toks.append(f"cond={names.get(c, c)}")
    if c and c != 31: toks.append(f"goto={M.fld(w, M.F_ADDR)}")
    return " ".join(toks)
