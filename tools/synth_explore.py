#!/usr/bin/env python3
"""Fast local synthesis for area exploration (CMOS5L, same ABC script as LibreLane).

Replicates the LibreLane Yosys.Synthesis step closely enough to compare RTL and
strategy changes in about a minute instead of a four hour CI run.  It is not a
signoff tool: the real numbers come from the Tiny Tapeout flow.

  synth_explore.py --pdk-root DIR --strategy "AREA 0" --out OUT [--src DIR] [--top NAME]

Prints the mapped cell area and the cell breakdown.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

LIBRELANE_ABC = os.environ.get("LIBRELANE_ABC", "")


def abc_script(strategy, out_dir, clock_ns=20.0, fanout=10, buffering=False, sizing=False):
    # Same recipes as librelane/scripts/pyosys/construct_abc_script.py
    sys.path.insert(0, LIBRELANE_ABC)
    from construct_abc_script import ABCScriptCreator
    cfg = {
        "CLOCK_PERIOD": clock_ns,
        "SYNTH_ABC_LEGACY_REFACTOR": False,
        "SYNTH_ABC_LEGACY_REWRITE": False,
        "SYNTH_ABC_USE_MFS3": False,
        "SYNTH_ABC_AREA_USE_NF": False,
        "MAX_FANOUT_CONSTRAINT": fanout,
        "SYNTH_ABC_BUFFERING": buffering,
        "SYNTH_SIZING": sizing,
    }
    return ABCScriptCreator(cfg).generate_abc_script(out_dir, strategy)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdk-root", required=True)
    ap.add_argument("--strategy", default="AREA 0")
    ap.add_argument("--out", required=True)
    ap.add_argument("--src", default=os.path.join(os.path.dirname(__file__), "..", "src"))
    ap.add_argument("--top", default="tt_um_protoemu")
    ap.add_argument("--yosys", default="yosys")
    ap.add_argument("--buffering", action="store_true")
    ap.add_argument("--no-direct-buf", action="store_true")
    ap.add_argument("--exclude", default="sg13cmos5l_sighold sg13cmos5l_dfrbp_2 sg13cmos5l_lgcp_1 "
                                         "sg13cmos5l_slgcp_1 sg13cmos5l_sdfbbp_1")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    lib = glob.glob(os.path.join(a.pdk_root, "ciel/ihp-sg13/versions/*/ihp-sg13cmos5l/libs.ref/"
                                 "sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib"))[0]
    files = sorted(glob.glob(os.path.join(a.src, "*.v")))
    cfgs = os.path.join(a.src, "user_config.json")
    if os.path.exists(cfgs):
        listed = [x.replace("dir::", "") for x in json.load(open(cfgs))["VERILOG_FILES"]]
        files = [os.path.join(a.src, f) for f in listed]
    script = abc_script(a.strategy, a.out, buffering=a.buffering)
    dont = " ".join("-dont_use " + c for c in a.exclude.split())
    ys = f"""
read_liberty -lib {lib}
read_verilog -sv -D__pnr__ -D__librelane__ {' '.join(files)}
hierarchy -check -top {a.top}
proc
flatten
opt_expr
opt_clean
opt -nodffe -nosdff
fsm
opt
wreduce
peepopt
opt_clean
alumacc
share
opt
memory -nomap
opt_clean
opt -fast -full
memory_map
opt -full
techmap
opt -fast
abc -fast
opt -fast
hierarchy -check -top {a.top}
opt
opt_clean -purge
dfflibmap -liberty {lib} {dont}
abc -constr {a.out}/abc.sdc -liberty {lib} -script {script} {dont}
opt_clean
setundef -zero
hilomap -hicell sg13cmos5l_tiehi L_HI -locell sg13cmos5l_tielo L_LO
splitnets
opt_clean -purge
{'' if a.no_direct_buf else 'insbuf -buf sg13cmos5l_buf_1 A X'}
tee -o {a.out}/stat.rpt stat -liberty {lib}
write_verilog -noattr -noexpr -nohex -nodec {a.out}/netlist.v
"""
    open(os.path.join(a.out, "abc.sdc"), "w").write("set_driving_cell sg13cmos5l_buf_4\nset_load 0.033442\n")
    open(os.path.join(a.out, "run.ys"), "w").write(ys)
    p = subprocess.run([a.yosys, "-q", "-l", os.path.join(a.out, "yosys.log"), "-s", os.path.join(a.out, "run.ys")])
    rpt = open(os.path.join(a.out, "stat.rpt")).read()
    m = re.search(r"Chip area for module.*?: ([0-9.]+)", rpt)
    print("strategy:", a.strategy, "buffering:", a.buffering)
    print("area um2:", m.group(1) if m else "n/a")
    for line in rpt.splitlines():
        mm = re.match(r"\s+(\d+)\s+([0-9.E+]+)\s+sg13cmos5l_(\w+)", line)
        if mm and float(mm.group(2)) > 10000:
            print("  %-12s %7s %10s" % (mm.group(3), mm.group(1), mm.group(2)))
    return p.returncode


if __name__ == "__main__":
    sys.exit(main())
