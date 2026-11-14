#!/usr/bin/env python3
"""Mutation testing of linerx.v against the end-to-end USB / 10BASE-T RX tests."""
import os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "linerx.v")
MUTANTS = [
 ("NRZI inverted", "bit_d = (sym == prev_sym);", "bit_d = (sym != prev_sym);"),
 ("Manchester polarity", "bit_d = a_s;                                       // low->high = 1", "bit_d = ~a_s;"),
 ("phase snap inverted", "wire [8:0] snapped = (phr >= {1'b0, P}) ? P : 9'd0;", "wire [8:0] snapped = (phr >= {1'b0, P}) ? 9'd0 : P;"),
 ("double-decision guard removed", "if (ph == P + Phalf && !edge_man) begin", "if (ph == P + Phalf) begin"),
 ("USB sample point late", "if (ph == Phalf) begin\n          if (sym == 2'b00)", "if (ph == Phalf + 9'd9) begin\n          if (sym == 2'b00)"),
 ("EOP on wrong symbol", "if (sym == 2'b00)      end_v = 1'b1;", "if (sym == 2'b11)      end_v = 1'b1;"),
 ("USB edge does not resync", "if (mode == 2'd1) ph <= 9'd1;\n          else", "if (mode == 2'd1) ph <= ph + 9'd1;\n          else"),
 ("partial byte not aligned", "push_d = sh >> (4'd8 - nb);", "push_d = sh;"),
 ("bit count frozen", "bitcnt <= (bitcnt == 16'hFFFF) ? bitcnt : bitcnt + 16'd1;", "bitcnt <= bitcnt;"),
 ("FIFO overrun threshold", "if (cnt == 4'd8) overrun <= 1'b1;", "if (cnt == 4'd9) overrun <= 1'b1;"),
 ("start needs no J->K", "{a_p, b_p} == 2'b01) ||", "1'b1) ||"),
]
def run(text):
    d = tempfile.mkdtemp(); f = os.path.join(d, "linerx.v"); open(f, "w").write(text)
    r = subprocess.run(["make", f"SIM_BUILD={os.path.join(d,'sb')}", f"LINERX_V={f}", "COCOTB_TEST_MODULES=test_linerx"],
                       cwd=os.path.join(ROOT, "test", "sys"), capture_output=True, text=True)
    shutil.rmtree(d, ignore_errors=True)
    return "FAIL=0" in (r.stdout + r.stderr) and "PASS=4" in (r.stdout + r.stderr)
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
