# attempt-4

RTL for the 60 MHz target. Changes versus attempt-3:

1. `rst_tree.v`: async assert, sync release, 10 registered leaf resets; SERV reset registered.
2. `lane_core` takes registered one-hot table-write and CSR strobes from `project.v`.
3. Lane X slice selects are registered one-hot.

Support changes (source lists, reset idle clocks) are in `support_files.patch`.
RTL regression: 30 runs, 89 tests, 0 failures. Gate-level and CI not run yet.
