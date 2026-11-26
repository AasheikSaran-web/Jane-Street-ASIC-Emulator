#!/usr/bin/env python3
"""Mutation testing of linerx.v against the end-to-end USB / 10BASE-T RX tests."""
import os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "linerx.v")
MUTANTS = [
 ("transition code inverted", "(code == 2'd1) ? (sym == prev_sym) : a_s", "(code == 2'd1) ? (sym != prev_sym) : a_s"),
 ("two-phase polarity", "bit_d = a_s ^ invert;  // second half level", "bit_d = ~a_s ^ invert;  // second half level"),
 ("invert ignored", "^ invert;  // decoded bit", ";  // decoded bit"),
 ("phase snap inverted", "wire [8:0] snapped = (phr >= {1'b0, P}) ? P : 9'd0;", "wire [8:0] snapped = (phr >= {1'b0, P}) ? 9'd0 : P;"),
 ("double-decision guard removed", "if (ph == P + Phalf && !is_edge) begin", "if (ph == P + Phalf) begin"),
 ("sample point late", "if (ph == Phalf) begin\n          if (endm == 2'd1", "if (ph == Phalf + 9'd9) begin\n          if (endm == 2'd1"),
 ("end symbol compare wrong", "endm == 2'd1 && sym == esym", "endm == 2'd1 && sym != esym"),
 ("edge does not resync", "if (!phase2) ph <= 9'd1;", "if (!phase2) ph <= ph + 9'd1;"),
 ("partial byte not aligned", "push_d = sh >> (4'd8 - nb);", "push_d = sh;"),
 ("bit count frozen", "bitcnt <= (bitcnt == 16'hFFFF) ? bitcnt : bitcnt + 16'd1;", "bitcnt <= bitcnt;"),
 ("FIFO overrun threshold", "if (cnt == 4'd8) overrun <= 1'b1;", "if (cnt == 4'd9) overrun <= 1'b1;"),
 ("start needs no symbol change", "if (sym == ssym && psym != ssym) begin", "if (sym == ssym) begin"),
 ("two-pin edge ignores B", "wire is_edge = two_pin ? ((a_s != a_p) | (b_s != b_p)) : (a_s != a_p);", "wire is_edge = (a_s != a_p);"),
 ("single-pin end symbol uses B", "wire [1:0] esym  = two_pin ? endsym   : {endsym[1], 1'b0};", "wire [1:0] esym  = endsym;"),
 ("violation end ignored", "end else if (endm == 2'd2) end_v = 1'b1;", "end"),
]
def run(text):
    d = tempfile.mkdtemp(); f = os.path.join(d, "linerx.v"); open(f, "w").write(text)
    r = subprocess.run(["make", f"SIM_BUILD={os.path.join(d,'sb')}", f"LINERX_V={f}", "COCOTB_TEST_MODULES=test_linerx"],
                       cwd=os.path.join(ROOT, "test", "sys"), capture_output=True, text=True)
    shutil.rmtree(d, ignore_errors=True)
    out = r.stdout + r.stderr
    return "FAIL=0" in out and "TESTS=" in out
def main():
    orig = open(SRC).read()
    print("baseline passes:", run(orig))
    surv = []
    for name, a, b in MUTANTS:
        if a not in orig:
            print(f"  [pattern missing] {name}"); surv.append(name + " (pattern missing)"); continue
        ok = run(orig.replace(a, b, 1))
        print(f"  {'SURVIVED' if ok else 'killed  '}  {name}", flush=True)
        if ok: surv.append(name)
    print(f"\n{len(MUTANTS)-len(surv)}/{len(MUTANTS)} mutants killed")
    if surv: print("survivors:", surv)
    sys.exit(1 if surv else 0)
if __name__ == "__main__":
    main()
