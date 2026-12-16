# Hardening results (IHP SG13CMOS5L, Tiny Tapeout ttihp27a template)

Flow: LibreLane 3.1.0rc1 (librelane/librelane:3.1.0rc1), PDK ihp-sg13cmos5l,
tt-support-tools main, template ttihp-verilog-template main @ 3b87b05, tiles 8x4.
Core area 1,208,172 um^2. Branch: cmos5l.

| Run | Config change (vs template) | Result |
|---|---|---|
| 1 | Template defaults: density 60, SYNTH_STRATEGY "DELAY 4", 20 ns | Failed at CTS (stage 35): GPL-0302, legalizer left 40 overlaps (DPL-0033) |
| 3 | Density 68 | Same CTS failure. Global placement util 87.0%, after CTS 85.5%; 72,578 cells after synthesis |
| 4 | Density 68 + SYNTH_STRATEGY "AREA 0" | Full flow completes (2h45m). Fails only slow-corner setup |
| 5 | Run 4 + RSZ_CORNERS (slow/typ/fast), RUN_POST_GRT_RESIZER_TIMING, RUN_POST_GRT_DESIGN_REPAIR, PL_TIMING_DRIVEN | Failed at ResizerTimingPostCTS (stage 37): 3 overlaps (DPL-0033), no room for setup-repair cells |
| 4b | Rerun of run 4 config | Same as run 4 (3h): only slow-corner setup fails |

## Run 4 details (current best, config committed)

- Synthesis area: 729,888 um^2 (was 1,005,581 um^2 with DELAY 4, -27%).
  DELAY 4 inserted ~29.5K buffers (~25% of area) via ABC `buffer -N 10` + upsize.
- Detailed routing violations: 3760 -> 638 -> 455 -> 6 -> 0.
- Magic DRC: 0. LVS: circuits match uniquely. Antenna: 0 (35 diodes).
- Hold: clean in all corners.

| Corner | Setup WNS | Fmax |
|---|---|---|
| nom_fast_1p32V_m40C | +10.55 ns | 105.9 MHz |
| nom_typ_1p20V_25C | +5.51 ns | 69.0 MHz |
| nom_slow_1p08V_125C | -3.365 ns (TNS -315.3 ns, 248 endpoints) | 42.8 MHz |

Warnings: max slew 316 (slow) / 35 (typ), max cap 16, max fanout 14.

### Critical path (slow corner)
s_addr[2] (SERV bus address) -> bus_addr mux (project.v) -> lx_sel / w_ctrl decode
-> c_start / c_abort -> enter (lanex.v) -> mem[enter_pc] step-table read
-> lx_out / lx_oe / u_lx.rx_sh / u_lx.last_bit.
About 16 of ~35 stages are buf_1 fanout buffers (0.6-1.3 ns each).

## Open options to reach 50 MHz in the slow corner
1. Slow-corner resizer + larger legalizer displacement (PL_MAX_DISPLACEMENT_X/Y 1000/200).
2. RTL: register c_start / c_abort in lane.v and lanex.v (1-cycle latency; update models/tests).
3. RTL: async reset for control registers (removes per-flop tiehi + sync-reset logic, ~5% area).
4. Fallback: CLOCK_PERIOD 24-25 ns (40-42 MHz).

Full reports: harden_run*.zip (kept outside git).
