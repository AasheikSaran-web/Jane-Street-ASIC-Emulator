# 60 MHz timing candidate

RTL snapshot with extra register stages on the paths that limit the 50 MHz run
(run 6: slow-corner setup slack +0.10 ns at 20 ns). Not yet run through CI.

Changed files, compared with `src/`:

| File | Change |
|---|---|
| `serv_host.v` | Data requests go through a registered stage, acknowledge delayed by one cycle |
| `project.v` | Bus write/read/address/data registered after the host/SERV mux |
| `host_if.v` | One extra wait state before the read data is captured |
| `lane.v` | Registered current step word and registered step-end flag; live table writes kept |
| `lanex.v` | Registered step-end flag |

Not changed: lane X `pin_s` path (feeds the branch decision directly).

Status when pushed: area 665,364 um2 (+1.0 %), RTL tests passing so far with no
failures, unit tests pass against the unchanged lane and lane X models.
Gate-level tests, timing and CI were not run.

To try it, copy `60 MHz/src/*.v` over `src/` and set `CLOCK_PERIOD` to 16.6667.

## Result

CI harden run 8 at 16.67 ns failed: slow-corner WNS -5.39 ns, 99 failing endpoints,
area 847,862 um2. Do not use this snapshot for submission. See `../attempt-2`.
