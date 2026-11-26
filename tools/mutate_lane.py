#!/usr/bin/env python3
"""Mutation testing of lane.v: each mutant is a small plausible RTL bug.
The random golden-model comparison must FAIL (kill) every mutant.
Usage: .venv/bin/python tools/mutate_lane.py   (run from repo root)"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "lane.v")

MUTANTS = [
    ("cond12 polarity", "(txc != 3'd0);\n      4'd13", "(txc == 3'd0);\n      4'd13"),
    ("iter cond NZ->Z", "4'd2:  cond_true = (iter != 4'd0);", "4'd2:  cond_true = (iter == 4'd0);"),
    ("pin low cond uses high", "cond_true = ~pin_s[x_cond[1:0]];", "cond_true = pin_s[x_cond[1:0]];"),
    ("mismatch -> equal", "(pin_s[sample_pin] != last_bit)", "(pin_s[sample_pin] == last_bit)"),
    ("mismatch uses data pin", "(pin_s[sample_pin] != last_bit)", "(pin_s[data_pin] != last_bit)"),
    ("parity not odd-inverted", "(par_exit ^ par_odd)", "(par_exit)"),
    ("rx shift dir swapped", "{rx_sh[6:0], samp_val}  // next\n                                    : {samp_val, rx_sh[7:1]}",
     "{samp_val, rx_sh[7:1]}  // next\n                                    : {rx_sh[6:0], samp_val}"),
    ("tx shift fill 1", "{1'b0, tx_a[7:1]}", "{1'b1, tx_a[7:1]}"),
    ("empty pop value", "8'hFF : txf[txr]", "8'h00 : txf[txr]"),
    ("od_data drive polarity", "ew[4 + data_pin] & ~dbit", "ew[4 + data_pin] & dbit"),
    ("comp pin not inverted", "o_n[comp_pin] = ~dbit", "o_n[comp_pin] = dbit"),
    ("hold off by one", "imm_m1  = (e_imm == 8'd0) ? 8'd0 : (e_imm - 8'd1)",
     "imm_m1  = (e_imm == 8'd0) ? 8'd0 : e_imm"),
    ("tick div off by one", "div_m1  = (tick_div == 16'd0) ? 16'd0 : (tick_div - 16'd1)", "div_m1  = tick_div"),
    # NOTE: "iter load/dec priority flipped" was removed: with the parity-slot
    # encoding (ILOAD+IDEC) that mutant is provably equivalent (shadowed).
    ("keep ignored", "o_n  = (ew[3:0] & ~keep) | (pout & keep);", "o_n  = ew[3:0];"),
    ("keep oe ignored", "oe_n = (ew[7:4] & ~keep) | (poe  & keep);", "oe_n = ew[7:4];"),
    ("parity slot touches iter", "iter     <= e_ps ? iter :", "iter     <= e_ps ? iter - 4'd1 :"),
    ("parity slot shifts rx", "wire do_rx      = step_end & x_samp & ~x_ps;", "wire do_rx      = step_end & x_samp;"),
    ("par not cleared on iter load", "(e_iload ? 1'b0 :", "(e_iload ? par_exit :"),
    ("rx push uses old rx", "rxf[rxw] <= rx_n;", "rxf[rxw] <= rx_sh;"),
    ("rx full threshold", "(rxc != 3'd4);  // push\n  wire rx_push_ovf", "(rxc != 3'd5);  // push\n  wire rx_push_ovf"),
    ("done not cleared on enter", "running  <= 1'b1;  // active\n          done     <= 1'b0;  // finished", "running  <= 1'b1;  // active"),
    ("sample pin ignored", "samp_val   = pin_s[sample_pin]", "samp_val   = pin_s[0]"),
    ("sync stage removed", "pin_s <= pin_m;", "pin_s <= pin_in_raw;"),
    ("overflow flag missing", "if (w_tx & (txc == 3'd4))    tx_overflow <= 1'b1;", ""),
    ("branch never taken", "wire [3:0] nxt_pc = cond_true ? x_addr : (pc + 4'd1);",
     "wire [3:0] nxt_pc = (pc + 4'd1);"),
    ("halt ignored", "wire halt_now = step_end & (x_cond == 4'd15);", "wire halt_now = 1'b0;"),
    ("abort keeps pins", "running <= 1'b0;  // active\n        done    <= 1'b0;  // finished\n        pout    <= idle_out;  // output\n        poe     <= idle_oe;  // enable",
     "running <= 1'b0;  // active\n        done    <= 1'b0;  // finished"),
]


def run(src_text):
    d = tempfile.mkdtemp()
    f = os.path.join(d, "lane.v")
    open(f, "w").write(src_text)
    env = dict(os.environ, LANE_V=f)
    r = subprocess.run(["make", f"SIM_BUILD={os.path.join(d, 'sb')}", f"LANE_V={f}"],
                       cwd=os.path.join(ROOT, "test", "lane"), env=env,
                       capture_output=True, text=True)
    shutil.rmtree(d, ignore_errors=True)
    out = r.stdout + r.stderr
    return ("PASS=1" in out), out


def main():
    orig = open(SRC).read()
    ok, out = run(orig)
    print("baseline passes:", ok)
    if not ok:
        print(out[-2000:])
        sys.exit("baseline must pass")
    survived = []
    for name, a, b in MUTANTS:
        if a not in orig:
            print(f"  [pattern missing] {name}")
            survived.append(name + " (pattern missing)")
            continue
        passed, _ = run(orig.replace(a, b, 1))
        print(f"  {'SURVIVED' if passed else 'killed  '}  {name}", flush=True)
        if passed:
            survived.append(name)
    print(f"\n{len(MUTANTS) - len(survived)}/{len(MUTANTS)} mutants killed")
    if survived:
        print("survivors:", survived)
    sys.exit(1 if survived else 0)


if __name__ == "__main__":
    main()
