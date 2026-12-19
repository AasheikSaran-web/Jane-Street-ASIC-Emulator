# Attempt 2: fixes for the failures in the first 60 MHz run

The first candidate (`../60 MHz`) failed the 60 MHz CI harden (run 8): slow-corner
setup WNS -5.39 ns, 99 failing endpoints, area 847,862 um2 (70.2 % of the core).
The failing paths were `bus_addr` -> read mux (57), `rst_n` -> logic (30) and the
lane X `pin_s` branch (10).

This snapshot keeps the stages from `60 MHz` (SERV request stage, registered bus,
registered lane step word and step-end flag) and adds:

| Change | Files |
|---|---|
| Real async reset pin instead of a synchronous reset on 8 blocks; `rst_n` removed from the table-write and clock-gate enables | crc_engine, host_if, lane, lanex, linerx, project |
| Per-block registered write/read strobes and addresses (kept with `keep`) | project |
| Registered read data per block and a registered read select; one more wait cycle in the host and SERV | project, host_if, serv_host |
| Lane X reads both candidate next entries and entry 0 in parallel; the branch condition only selects | lanex |

SERV keeps its synchronous reset (it also depends on `run`).

Status when committed:
* RTL tests: 30 of 30 runs, 89 tests, 0 failures (system, Tiny Tapeout entry, FPGA
  simulation, lane and lane X unit tests, third-party reference modules).
* Local synthesis (AREA 0): 675,641 um2, 7,443 flops. `main` is 658,475 um2.
* NOT run: gate-level tests, CI harden, timing. It is not known whether this closes
  at 16.67 ns.

To try it: copy `attempt-2/src/*.v` over `src/` and set `CLOCK_PERIOD` to 16.6667.
