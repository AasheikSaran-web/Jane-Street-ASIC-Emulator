# Attempt 3: fixes for the failures in run 10 (attempt-2 at 60 MHz)

Run 10 (attempt-2, 16.67 ns) failed: slow-corner setup WNS -7.91 ns, TNS -483 ns,
158 failing endpoints; fast-corner hold -0.36 ns (106 paths). Only three start-point
groups failed; every other start point had at least +3.8 ns of slack.

| Group | Worst slack | Endpoints | Cause |
|---|---|---|---|
| `rst_n` | -7.91 ns | 31 | Synchronous reset on the SERV ROM output registers (`ib_rdt`, `db_rdt`); synthesis placed it at the head of the ~18-level ROM logic |
| `u_lx.pc` | -6.97 ns | 97 | Lane X table read: select decode drives the whole table over long wires through weak gates |
| `cr_a[3:0]` | -5.94 ns | 28 | 12-bit address compare inside the CRC engine |

## Changes against attempt-2

| Change | Files |
|---|---|
| `ib_rdt` and `db_rdt` lose their reset (data registers, gated by the acknowledges) | serv_host |
| CRC engine takes 4 registered write strobes and 4 registered read selects; the address compare is gone | crc_engine, project |
| Lane X next-entry and branch-target selects are registered in 8 slices of 6 bits, so each copy drives 6 table bits | lanex |

## Status when committed

* RTL tests: 30 of 30 runs, 89 tests, 0 failures.
* Verilator lint: no errors.
* Local synthesis (AREA 0): 676,375 um2 (attempt-2: 675,641 um2), 7,461 flops, all 80 slice flops kept.
* NOT run: gate-level tests, CI harden. Whether this closes at 16.67 ns is unknown.
* Hold is not addressed here. Suggested next step: raise `PL_RESIZER_HOLD_SLACK_MARGIN` and
  `GRT_RESIZER_HOLD_SLACK_MARGIN` in `src/config.json` (now 0.1 and 0.05).

To try it: copy `attempt-3/src/*.v` over `src/` and set `CLOCK_PERIOD` to 16.6667.
