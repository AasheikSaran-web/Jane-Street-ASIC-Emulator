#!/usr/bin/env python3
"""Mutation testing of lanex.v (see mutate_lane.py): every mutant must be killed
by the random golden-model comparison in test/lanex."""
import os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src", "lanex.v")
MUTANTS = [
 ("pin-high cond inverted", "cond_true = pin_s[x_cond - 5'd4];", "cond_true = ~pin_s[x_cond - 5'd4];"),
 ("pin-low cond not inverted", "cond_true = ~pin_s[x_cond - 5'd12];", "cond_true = pin_s[x_cond - 5'd12];"),
 ("mismatch uses data base", "(pin_s[sample_base] != last_bit)", "(pin_s[data_base] != last_bit)"),
 ("mismatch -> equal", "(pin_s[sample_base] != last_bit)", "(pin_s[sample_base] == last_bit)"),
 ("ev_start reads stop flag", "else if (x_cond == 5'd22)                    cond_true = fl_start;", "else if (x_cond == 5'd22)                    cond_true = fl_stop;"),
 ("nev_start not inverted", "cond_true = ~fl_start;", "cond_true = fl_start;"),
 ("START ignores SCL high", "(pin_sp[0] & ~pin_s[0] & pin_s[1])", "(pin_sp[0] & ~pin_s[0])"),
 ("STOP wants SCL low", "(~pin_sp[0] & pin_s[0] & pin_s[1])", "(~pin_sp[0] & pin_s[0] & ~pin_s[1])"),
 ("EVCLR ignored", "(enter & ew[45])", "1'b0"),
 ("taken ev cond does not clear", "c_st = take_start |", "c_st = 1'b0 |"),
 ("entry width 4 -> 2", "(e_w == 2'd2) ? 3'd4 : 3'd1;\n\n  wire        pop_ok", "(e_w == 2'd2) ? 3'd2 : 3'd1;\n\n  wire        pop_ok"),
 ("exit width 4 -> 2", "(x_w == 2'd2) ? 3'd4 : 3'd1;", "(x_w == 2'd2) ? 3'd2 : 3'd1;"),
 ("msb group wrong nibble", "tx_a[7:4];", "tx_a[3:0];"),
 ("lsb rx insert position", "({4'd0, gs} << (4'd8 - {1'b0, x_wl}))", "({4'd0, gs} << 4'd7)"),
 ("TXSRC const gives zero", "else if (e_txs == 2'd2) tx_a = konst;", "else if (e_txs == 2'd2) tx_a = 8'h00;"),
 ("TXSRC ones gives zero", "else if (e_txs == 2'd3) tx_a = 8'hFF;", "else if (e_txs == 2'd3) tx_a = 8'h00;"),
 ("iter load 4 bits", "e_iload ? e_imm[4:0]", "e_iload ? e_imm[3:0]"),
 ("hold off by one", "imm_m1 = (e_imm == 8'd0) ? 8'd0 : (e_imm - 8'd1)", "imm_m1 = (e_imm == 8'd0) ? 8'd0 : e_imm"),
 ("od polarity", "ew[8 + data_base] & ~g[0]", "ew[8 + data_base] & g[0]"),
 ("keep ignored", "o_n  = (ew[7:0] & ~keep) | (pout & keep);", "o_n  = ew[7:0];"),
 ("halt ignored", "wire halt_now = step_end & (x_cond == 5'd31);", "wire halt_now = 1'b0;"),
 ("multi-pin bit order", "if (j < e_wl) o_n[(data_base + j) & 7] = g[j];", "if (j < e_wl) o_n[(data_base + j) & 7] = g[3 - j];"),
 ("sample base ignored", "gs[k] = pin_s[(sample_base + k) & 7];", "gs[k] = pin_s[k & 7];"),
 ("rx push uses old rx", "rxf[rxw] <= rx_n;", "rxf[rxw] <= rx_sh;"),
 ("sync stage removed", "pin_s <= pin_m;", "pin_s <= pin_in_raw;"),
 ("abort keeps pins", "running <= 1'b0; done <= 1'b0; pout <= idle_out; poe <= idle_oe;", "running <= 1'b0; done <= 1'b0;"),
]
def run(text):
    d = tempfile.mkdtemp(); f = os.path.join(d, "lanex.v"); open(f, "w").write(text)
    r = subprocess.run(["make", f"SIM_BUILD={os.path.join(d,'sb')}", f"LANEX_V={f}"], cwd=os.path.join(ROOT, "test", "lanex"),
                       env=dict(os.environ, LANEX_V=f), capture_output=True, text=True)
    shutil.rmtree(d, ignore_errors=True)
    return "PASS=1" in (r.stdout + r.stderr)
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
