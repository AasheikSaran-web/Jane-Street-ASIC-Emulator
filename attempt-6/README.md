# attempt-6

RTL for the 60 MHz target. Changes versus attempt-4 (run 13: slow WNS -2.45 ns):

1. `rep_reg.v`: keep_hierarchy register so replicated copies are not merged by synthesis
   (in attempt-4 the 10 reset leaves, per-lane address copies and the 8 lane X slice selects collapsed to one flop each).
2. `rst_tree.v`: 10 separate reset leaf flops fed from one synchroniser.
3. Reset no longer feeds data logic: SERV address/select regs use async reset only, SERV stage control uses registered `srst`, FIFO storage writes moved out of reset blocks (lane, lane X, line receiver).
4. `lane_core` takes a registered one-hot read select (16 table entries + 5 CSRs), no address decode.
5. Lane X slice selects are real per-slice copies.

Support changes (source lists, `user_config.json`, reset idle clocks) are in `support_files.patch`.
Local checks: lint clean, RTL regression 30 runs / 89 tests / 0 failures, local synthesis 7,753 flops, 691,350 um2, replicas preserved.
Not run yet: gate-level tests, CI timing. Suggested flow config: CLOCK_PERIOD 16.6667, hold margins PL 0.1 / GRT 0.15 (try GRT 0.25).
