#!/usr/bin/env python3
"""Mutation testing of linerx.v against the USB / 10BASE-T / CAN-RX / stuffing tests."""
import os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "linerx.v")
MUTANTS = [
 ("transition code inverted", "(code == 2'd1) ? (sym == prev_sym) : a_s", "(code == 2'd1) ? (sym != prev_sym) : a_s"),
 ("two-phase polarity", "bit_d = a_s ^ invert;  // second half level", "bit_d = ~a_s ^ invert;  // second half level"),
 ("invert ignored", "^ invert;  // decoded bit", ";  // decoded bit"),
 ("phase snap inverted", "wire [8:0] snapped = (phr >= {1'b0, P}) ? P : 9'd0;", "wire [8:0] snapped = (phr >= {1'b0, P}) ? 9'd0 : P;"),
 ("double-decision guard removed", "if (ph == P + Phalf && !is_edge) begin", "if (ph == P + Phalf) begin"),
 ("sample point late", "if (ph == Sp) begin\n          if (endm == 2'd1", "if (ph == Sp + 9'd9) begin\n          if (endm == 2'd1"),
 ("end symbol compare wrong", "endm == 2'd1 && sym == esym", "endm == 2'd1 && sym != esym"),
 ("edge does not resync", "if (!phase2) ph <= 9'd1;", "if (!phase2) ph <= ph + 9'd1;"),
 ("partial byte not aligned", "push_d = sh >> (4'd8 - nb);", "push_d = sh;"),
 ("bit count frozen", "bitcnt <= (bitcnt == 16'hFFFF) ? bitcnt : bitcnt + 16'd1;", "bitcnt <= bitcnt;"),
 ("FIFO overrun threshold", "if (cnt == 4'd8) overrun <= 1'b1;", "if (cnt == 4'd9) overrun <= 1'b1;"),
 ("start needs no symbol change", "if (sym == ssym && psym != ssym) begin", "if (sym == ssym) begin"),
 ("two-pin edge ignores B", "wire is_edge = two_pin ? ((a_s != a_p) | (b_s != b_p)) : (a_s != a_p);", "wire is_edge = (a_s != a_p);"),
 ("single-pin end symbol uses B", "wire [1:0] esym  = two_pin ? endsym   : {endsym[1], 1'b0};", "wire [1:0] esym  = endsym;"),
 ("stuff violation polarity", "if (bit_d == lastb) viol <= 1'b1;", "if (bit_d != lastb) viol <= 1'b1;"),
 ("stuff run threshold", "run + 4'd1 == st_n &&", "run + 4'd1 == st_n + 4'd1 &&"),
 ("stuff bit kept as data", "wire data_v    = bit_v & ~is_stuff;", "wire data_v    = bit_v;"),
 ("ones-only ignored", "(!st_ones || bit_d)", "1'b1"),
 ("stuffed region unbounded", "(skip || ecrc == 16'd0 || bn <= ecrc)", "(1'b1)"),
 ("crc feed one bit late", "(ecrc == 16'd0) | (bn <= ecrc));", "(ecrc == 16'd0) | (bn <= ecrc + 16'd1));"),
 ("crc feed bit inverted", "assign crc_b = bit_d;", "assign crc_b = ~bit_d;"),
 ("ack condition inverted", "((rp0[18:17] == 2'd1) & crc_zero)", "((rp0[18:17] == 2'd1) & ~crc_zero)"),
 ("error condition inverted", "((rp1[18:17] == 2'd2) & ~crc_zero)", "((rp1[18:17] == 2'd2) & crc_zero)"),
 ("fire counts old number", "(data_v & (bn == rp0[15:0]) & c0ok)", "(data_v & (bitcnt == rp0[15:0]) & c0ok)"),
 ("violation never fires", "(viol_now & rp1[19])", "1'b0"),
 ("reply level inverted", "rep_l <= pend_l;", "rep_l <= ~pend_l;"),
 ("reply one interval short", "if (rn == 4'd1) rep_act <= 1'b0;", "if (rn == 4'd2) rep_act <= 1'b0;"),
 ("reply starts mid-interval", "wire bnd = pend & (ph == (phase2 ? twoP - 9'd1 : P - 9'd1));", "wire bnd = pend & (ph == (phase2 ? twoP - 9'd1 : P - 9'd10));"),
 ("sample point register ignored", "wire [8:0] Sp    = (spt == 8'd0) ? Phalf : {1'b0, spt};", "wire [8:0] Sp    = Phalf;"),
 ("violation does not stop frame", "wire endx      = end_v | (viol_now & stop_v);", "wire endx      = end_v;"),
 ("idle run end early", "irun >= idle_n) end_v", "irun + 4'd1 >= idle_n) end_v"),
 ("idle drive ignored", "assign rep_oe  = rep_act | (idle_drv & (armed | active | pend));", "assign rep_oe  = rep_act;"),
 ("violation end ignored", "end else if (endm == 2'd2) end_v = 1'b1;", "end"),
]
def run(text):
    d = tempfile.mkdtemp(); f = os.path.join(d, "linerx.v"); open(f, "w").write(text)
    r = subprocess.run(["make", f"SIM_BUILD={os.path.join(d,'sb')}", f"LINERX_V={f}", "COCOTB_TEST_MODULES=test_linerx,test_can_rx,test_stuff_generic"],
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
