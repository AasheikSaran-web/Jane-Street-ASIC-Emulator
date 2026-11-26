# Protocol Emulator ASIC — Research Notes

Working knowledge base compiled before writing any RTL for Jane Street's
Protocol Emulator ASIC competition. Synthesized from: Jane Street's official
competition post, prior/competing Tiny Tapeout submissions, canonical
UART/SPI/I2C/JTAG reference designs, and cocotb verification practice.
This is a living reference, not a spec — update as new facts surface.

## 1. Competition ground truth (confirmed from Jane Street's official blog post)

- **Required protocols: UART, SPI, I2C only.**
  - Stretch goals: low-speed USB, 10BASE-T Ethernet.
  - "Additional things to consider" (not required): JTAG, SWD, PS/2, CAN.
    JTAG was never mandatory — it can drop out of the critical path.
- **Area budget: 8×4 Tiny Tapeout tiles = 32 tiles** (~1.0 mm², ~1K logic
  cells/tile ≈ 32K cells). CORRECTED 2026-11-13: the official post was
  updated Nov 9 — 8×4 is now confirmed final for the March 2027 shuttle
  (earlier notes here said 6×4; that was stale). Set `tiles: "8x4"` in
  `info.yaml`. IHP SRAM macros explicitly allowed (more than one is fine).
- **Selection:** ~**four** designs will be taped out; winners announced early
  Feb 2027. Judged on novelty/flexibility, not protocol count.
- **Official FAQ facts:** clock comes from the demo board's RP2350, 60 MHz
  confirmed OK (max output ~66 MHz, ~10 ns pad round trip); 24 digital pins
  (8 in/8 out/8 bidir) + clk/rst, 3.3V, no analog pads; design must reset via
  `rst_n` and reload its program after being deselected (state is lost);
  does not have to be a CPU; running protocols concurrently and
  controller+target roles are a plus; for USB/Ethernet, the more line coding,
  CRC and clock recovery the chip does itself the better.
- **Required submission contents:** public repo with RTL + tests + passing
  GDS/precheck, architecture/ISA docs, **an assembler/toolchain with example
  programs**, and a verification write-up (write-up weighted heavily;
  gate-level sim strongly recommended; AI use must be described).
- **Full RTL-to-GDS required**, including place-and-route and timing closure
  ("run the full place-and-route flow and check timing"). Must use the
  CMOS5L Verilog template Jane Street provides.
- **Judging criteria — the critical one:** flexibility / post-fabrication
  **reprogrammability** is explicitly called out as *"the main thing."*
  A design supporting fewer protocols with a better architecture can beat
  one supporting more protocols via brute enumeration. They're also
  interested in "novel approaches to design and verification methodology."
- **Not specified:** whether TX/RX or master/slave must both be supported
  per protocol — silent in the official text. No fixed pin-count budget.
- Deadline: Jan 18, 2027. Questions: asic-competition@janestreet.com.
  No reference architecture or starter RTL provided beyond the template.

### Implication for our architecture

A bank of hard-wired, protocol-specific FSMs (one dedicated UART FSM, one
dedicated SPI FSM, etc.) is simple and highly verifiable, but it is *not*
reprogrammable by definition — it cannot be made to emulate a protocol it
wasn't built for after fabrication. Since reprogrammability is explicitly
the main judged criterion, this needs to be weighed against something
closer to a small program-loaded sequencer (RP2040-PIO-style microcode, or
a minimal soft-CPU like PivotVLSI's quad-core approach) that can plausibly
run protocols it wasn't hard-wired for. **This fork is unresolved — decide
deliberately before committing to one architecture.**

## 2. What other entrants in this same competition are doing

Found incidentally via GitHub search (public repos, not confidential):
`2AMLogic/sg13cmos5l-protocol-emulator`, `inductor69/ttihp-verilog-template`
("ProtoCore"), `motabablu/tt-pio-core`, `Chanclon/protocol-emulator`,
`JoshuaShunk/protocol-emulator-asic`, `Raghuveer22/jane-street-protocol-emulator`.

### Three families the field is converging on

Deep investigation of the two most substantial entries (below) shows the
competition splitting into three architectural families, not two:

1. **Fixed hardware dividers/FSMs per protocol** — what we were about to
   build originally. Simple, verifiable, not reprogrammable by
   construction. Rejected (§5).
2. **Vertical-ISA soft sequencer, no general CPU** (ProtoCore,
   tt-pio-core, and — confirmed in depth —
   **`Raghuveer22/jane-street-protocol-emulator`**). Cycle-counted
   firmware loops on a tiny instruction-decoded engine; bit timing becomes
   a software constant. This is architecturally RP2040 PIO, independently
   reinvented, sometimes down to matching names.
3. **Fixed-function reprogrammable hardware blocks, no general ISA at
   all** (`JoshuaShunk/protocol-emulator-asic`). Per-lane sequencers with
   hard-wired cycle counts, configured rather than programmed, paired with
   dedicated assist hardware (fine-delay timing, line decoders, CRC).

Our design (§5) is the only one found so far combining a real
general-purpose CPU (SERV) with reprogrammable lanes — i.e. family 2's
flexibility with genuine on-chip compute behind it, not just a byte-wide
host-driven load path.

### `Raghuveer22/jane-street-protocol-emulator` — detailed findings

Most advanced entry found: complete working RTL (`src/pin_engine.v`, 356
lines) plus a passing cocotb suite, not just planning docs. It is, point
for point, an independently-built RP2040 PIO clone:

| PIO concept | Their name |
|---|---|
| Shared SM program memory | Two 32×16-bit `imem` banks, double-buffered (one runs, host fills the other, armed handoff on `HALT` or falling off word 31) |
| OSR / ISR shift registers | output shift / input shift |
| `x`/`y` scratch registers | `x` (4-bit loop counter) / `Y` (4-bit run-length counter) |
| `SET`/`OUT`/`IN`/`WAIT`/`JMP` | `SET`/`SHIFT`/`IN`/`WAIT`/`JMP` (11 opcodes total, incl. `OD`/`ODSHIFT` for open-drain, `XOR` for USB NRZI, `HOLD`, `MATCH`) |
| autopull / autopush | autopull / autopush (literally the same names) |
| sideset | `side` pin |
| TX/RX FIFO | TX/RX FIFO, 4 bytes deep each |

**No CPU anywhere** — the "host" is a raw external strobe interface
(`ui[0]`=write-strobe, `ui[3:1]`=8-command opcode, `uio[7:0]`=data byte).
Every instruction load and every FIFO byte during a streamed transfer has
to be driven from outside the chip, one clock at a time — there's no
on-die orchestration/compilation step. Already has working UART TX/RX,
SPI mode 0, I2C master (with NACK/ACK via `MATCH`), QSPI nibble (width-4
shift), and low-speed USB TX (`XOR`+`JMP` for NRZI + programmable bit
stuffing) — single lane only, no concurrency between protocols.

**Implication:** this independently confirms (not just in theory — in
working silicon-bound RTL) that the vertical-PIO-ISA mechanism is a
two-time-reinvented dead end for novelty (see also §5.4/§5.5's
prior-art findings on the same question). It also hands us a useful
feature checklist of what a *mature* cycle-counted sequencer needs
(open-drain support, variable shift width, FIFOs, match-halt,
differential/NRZI bit ops) even though we're not copying its vocabulary —
see §5.1/§5.5 for the horizontal-microcode mechanism we use instead, and
the structural differentiators (on-chip CPU, N=2 concurrent lanes) that
follow from not being this family.

### `JoshuaShunk/protocol-emulator-asic` — detailed findings

Infrastructure-only at the time checked (no chip RTL yet, same stage we
were at), but unusually sophisticated planning docs:

- **No general CPU** — hardware-only per-lane sequencers (fixed cycle
  count per instruction, not a general countable hold) + a hardware
  receive path (sampler → clock-recovery → line-decode) feeding a shift
  register. 4 lanes at 8×4 tiles, 2 lanes at 6×4.
- Host link is a plain UART command interface only (no byte-strobe
  protocol like Raghuveer22's).
- **Time-to-Digital Converters (TDC) + fine-delay outputs for sub-cycle
  timing resolution below the 20ns/50MHz clock period** — the standout
  differentiator, backed by a real Manchester-decode BER study showing
  error-free operation to 40 Mb/s with multi-hit TDC vs. 16 Mb/s without.
  **Decision: do not chase this.** It's a real, well-executed technique,
  but it targets a different problem (sub-cycle timing precision) than
  what wins this competition's stated judging criterion (reprogrammability),
  and building/verifying a TDC from scratch inside our remaining time
  budget is not a good trade against finishing the reprogrammable core.
- Hardware line-coding assist blocks built in from the start: 32-bit
  auto-push/pull shift registers, chainable NRZI, programmable
  bit-stuffing, Manchester, programmable-polynomial CRC. **Validates our
  CRC-accelerator pattern (§5.5)** — generalizes to a principle: pair a
  small general sequencer with a handful of named, fixed-function assist
  blocks for the specific heavy-lifting pieces (CRC, line coding) a
  minimal ISA can't afford to do in software, rather than trying to make
  the general engine do everything.
- A SUMP-compatible SRAM-backed capture unit (pin recording pluggable
  into sigrok/PulseView as a mini logic analyzer). **Decision: do not
  chase this either** — a nice-to-have demo feature, not something that
  advances reprogrammability or verification rigor directly, and real
  area/time cost for a debug convenience.
- A **5-gate verification pipeline**: cocotb cross-checked against both
  sigrok decoders and `cocotbext` bus models, **mutation testing via
  MCY**, **formal property proving via SymbiYosys** (with a meta-check
  that a planted bug must break the proof), **equivalence checking via
  EQY** for refactors, plus real FPGA+logic-analyzer hardware validation.
  **Worth adopting in spirit** — see §4's verification-ambition update.
  We don't need all five gates, but SymbiYosys formal checks on the
  horizontal-microcode engine's branch/hold logic (small, regular,
  formally tractable) is realistic and directly serves "novel
  verification methodology," which Jane Street explicitly said they value.
- **Named real IHP SRAM macros**, confirmed available via the
  CMOS5L→SG13G2 PDK symlink: `RM_IHPSG13_1P_64x16_c2`,
  `RM_IHPSG13_1P_256x8_c3_bm_bist`, `RM_IHPSG13_1P_256x16_c2_bm_bist`,
  `RM_IHPSG13_1P_512x16_c2_bm_bist`, `RM_IHPSG13_1P_1024x16_c2_bm_bist`.
  **This directly resolves §5.3's open risk as a pure PDK fact** — see
  §5.3's updated status.

### General patterns confirmed across multiple entrants

- Pin mapping patterns: fixed-direction signals go on `ui_in`/`uo_out`;
  anything needing runtime direction control goes on `uio` pins.
- **Documented real bug:** hard-coding `uio_oe` to a fixed value silently
  breaks I2C on actual silicon. Open-drain protocols need `uio_oe` toggled
  dynamically per phase (drive-low vs. release-to-Z) — never fixed.
- Universal pattern: **2-flop synchronizers on every asynchronous serial
  input** before any FSM logic touches it.
- Reset discipline: hold control strobes low through reset release; watch
  for clock-domain-crossing between any config/host interface and the core
  execution domain.

## 3. Canonical per-protocol concepts (needed regardless of which
   architecture we pick — these are the correctness building blocks)

### UART
- Classic FSM: IDLE → START (detect falling edge) → DATA (8 bit states) →
  STOP → IDLE, mirrored on TX with a baud-tick generator.
- **16× oversampling with mid-bit sampling** is the standard technique:
  run a counter at 16× baud rate, resync to the start bit's falling edge
  each frame, then sample at bit-center for every subsequent bit (some
  designs take 3 samples near center and majority-vote).
- Why: a naive "sample once per bit period" design has zero margin against
  clock mismatch or jitter near transitions; oversampling + center-sampling
  maximizes margin and re-syncs every frame instead of drifting across it.
- Top mistakes: sampling RX directly without a synchronizer first; treating
  RX as synchronous to TX instead of re-aligning each frame; skipping
  frame/stop-bit validation (a glitch misread as a start bit produces
  garbage bytes).

### SPI
- Master FSM: IDLE → ASSERT_CS → TRANSFER (self-generated SCLK via internal
  divider, MSB-first shift) → DONE → IDLE. Fully self-timed.
- Slave FSM is a different problem: no internal clock divider — SCLK is an
  external, asynchronous signal. Must synchronize SCLK/CS/MOSI through
  2-flop synchronizers and edge-detect on the synchronized copy, never use
  SCLK directly as an internal clock domain.
- CPOL sets SCLK idle level; CPHA sets which edge samples vs. shifts.
  Master/slave mode mismatch silently corrupts every bit with no error flag
  — this is one of the most common SPI bugs.
- Slave-specific pitfalls: treating SCLK as a true clock instead of a CDC
  problem; not tri-stating MISO when CS is deasserted (bus conflicts with
  other slaves); insufficient system-clock margin over SCLK frequency.

### I2C — hardest of the three required protocols
- FSM: IDLE → START → SEND_ADDR → ADDR_ACK → SEND/REC_DATA → DATA_ACK →
  STOP, mirrored passively on the slave side watching for START + address
  match.
- Both SDA and SCL are **open-drain and bidirectional**: drive low or
  release to high-Z, never drive high — and *read back* the line to know
  what's actually on the bus.
- **Clock stretching:** any slave can hold SCL low after the master
  releases it. A correct master must poll and wait for SCL to actually
  read back high, never assume release = high.
- **Arbitration:** a master that drives SDA high but reads back low while
  SCL is high has lost arbitration and must back off to IDLE.
- START = SDA falls while SCL high; STOP = SDA rises while SCL high; ACK =
  receiver pulls SDA low on the 9th clock. A SDA transition only counts as
  START/STOP while SCL is high — the same transition while SCL is low is
  just a data bit.
- Why it's harder than UART/SPI: both lines are bidirectional/open-drain,
  the clock is variable-width and can be stretched by either party, and
  correctness depends on continuously reading back self-driven signals to
  detect contention — none of which UART or SPI require.
- Top mistakes: no read-back on self-driven lines (silently breaks clock
  stretching/arbitration); driving push-pull instead of open-drain
  semantics (bus contention damage); mishandling repeated-START/STOP edge
  cases relative to SCL's level.

### JTAG (bonus only, not required)
- IEEE 1149.1 TAP: 16-state FSM entirely TMS-driven: Test-Logic-Reset,
  Run-Test/Idle, Select-DR-Scan, Capture-DR, Shift-DR, Exit1-DR, Pause-DR,
  Exit2-DR, Update-DR, and the mirrored -IR states for the instruction
  register path.
- TCK clocks every state transition and all shift registers; TMS sampled
  on TCK's rising edge decides the next state (every state has exactly two
  TMS-conditioned exits); TDI/TDO are only active during Shift-DR/Shift-IR,
  serially shifting through whichever register the current instruction
  selected (boundary-scan register, bypass register, IDCODE, etc.).
  Capture-DR/Capture-IR load a snapshot into the shift register on entry;
  Update-DR/Update-IR commit the shifted-in value to the real
  register/output on exit.
- Top mistakes: not treating TCK as its own clock domain relative to the
  core system clock (TDO and any state-driven outputs need proper
  synchronization if TCK is asynchronous); forgetting the mandatory
  5-consecutive-TMS=1 async reset path back to Test-Logic-Reset from any
  state (required by spec for interoperability); committing Update on the
  wrong TCK edge, which races against the next Capture.

### USB low-speed (1.5 Mbit/s) — stretch goal
- Physical layer: differential D+/D−. Low-speed idle is D− high (opposite
  polarity from full-speed, which idles D+ high). Data is **NRZI-encoded**:
  a logic `0` bit = a transition (toggle) on the line; a logic `1` bit = no
  transition. NRZI exists so the receiver can recover its clock from data
  transitions — USB has no separate clock wire.
- **Bit stuffing:** because NRZI `1`s produce no transition, a transmitter
  inserts a stuffed `0` after every six consecutive `1`s in the raw
  (pre-NRZI) stream, guaranteeing a transition at least every 7 bit times.
  The receiver discards the stuffed `0` after counting six `1`s; a 7th
  consecutive `1` is a bit-stuff error. Stuffing applies from SYNC's first
  bit through the CRC, but not to SYNC's own fixed pattern or EOP.
- **SYNC field:** every packet starts with the 8-bit raw value `0x80`
  (sent LSB-first), which after NRZI encoding produces the bus pattern
  KJKJKJKK — alternating transitions for bit/clock alignment, with the
  final KK (no transition) marking the start of the PID field.
- **Framing:** packet = SYNC + PID byte (4-bit type + its 1's-complement in
  the upper nibble) + type-specific fields + CRC + EOP. Device-relevant
  types: token packets OUT/IN/SETUP (ADDR+ENDP+CRC5), data packets
  DATA0/DATA1 (payload+CRC16, alternating per endpoint for sequencing),
  handshake packets ACK/NAK/STALL (PID only). **EOP** = SE0 (both lines
  driven low) held for 2 bit times, then J state for 1 bit time, then idle.
- **CRC:** CRC5 (poly x⁵+x²+1) over token ADDR+ENDP; CRC16 (poly
  x¹⁶+x¹⁵+x²+1) over data payload only; both are the 1's-complement of the
  division remainder.
- **Speed identification:** a 1.5 kΩ pull-up to 3.3V on D+ signals
  full-speed, on D− signals low-speed — sensed by the host immediately on
  connection, no protocol exchange needed.
- Top mistakes (device-side transceiver): no shared clock means the device
  free-runs and must tolerate the host's timing tolerance, so designs
  oversample the line (4x+) and recover bit timing from edges rather than
  locking a PLL to the host; the host's ~1ms keep-alive EOP must be treated
  as a non-event, not an error; bit-(de)stuffing counters must reset
  correctly across byte boundaries and must be excluded from SYNC/EOP;
  EOP detection needs a counted/debounced SE0 duration to distinguish a
  real 2-bit EOP from line noise or a much-longer bus-reset SE0.

### Ethernet 10BASE-T — stretch goal
- **Manchester encoding** (IEEE 802.3 convention): a low-to-high
  (rising) mid-bit transition = logical 1; a high-to-low (falling)
  mid-bit transition = logical 0 — every bit cell has exactly one
  mandatory transition at its midpoint, making the code self-clocking
  (receiver PLL locks straight to the data stream, no separate clock
  line) and DC-balanced (required for transformer-coupled lines, which
  cannot pass a DC component).
- **What's digital/on-chip-feasible vs. not:** MAC framing (preamble,
  SFD, addressing, length/type, payload, CRC32/FCS) and the Manchester
  encoder/decoder logic are fully synthesizable. The isolation
  transformer, line drivers sized for ~2.5V differential into 100Ω
  twisted pair, receive-side squelch, and Normal Link Pulse
  generation/detection (link integrity / legacy auto-negotiation) are
  analog and need an **external PHY/transformer module** — on IHP sg13g2
  without a dedicated line driver, the design would output a logic-level
  Manchester signal and rely on external hardware to actually drive the
  line. This bounds what "implementing 10BASE-T on this ASIC" can mean.
- **Frame format:** 7-byte alternating preamble (`10101010`...) + 1-byte
  SFD (`10101011`) for bit/byte sync, excluded from frame-size counts.
  Frame (destination address through FCS) is 64–1518 bytes. FCS is a
  32-bit CRC, polynomial `0x04C11DB7`, initial value `0xFFFFFFFF`, result
  complemented before transmission.
- **CSMA/CD:** required for a shared/half-duplex medium, but a
  point-to-point single-link emulator (one ASIC, one partner, no shared
  bus) has nothing to arbitrate — collision detection/backoff can be
  omitted entirely, the same way full-duplex switched links disable it.
- **Common minimal-implementation simplifications:** skip real
  auto-negotiation (force 10 Mbps), skip the NLP heartbeat if link state
  isn't needed, treat the Manchester codec as logic driving an external
  line-interface module rather than modeling the analog PMA layer,
  hardcode frame parameters instead of supporting jumbo/VLAN variants.
- Top mistakes: clock recovery must tolerate accumulated phase drift
  between mid-bit edges (100ns bit time at 10 Mbps, tight tolerance);
  DC-balance must hold bit-by-bit, not just on average, or the
  transformer core saturates; preamble must be long enough for the
  receiver PLL to lock before SFD arrives; idle/start-up states must
  avoid spurious edges that corrupt the first bits.

### NoC-link handshake protocol (bonus/demo — chosen differentiator)

- Not a real multi-hop network-on-chip (ruled out as an internal
  interconnect choice — see §5.5's concept-fit log). This is the
  *point-to-point link-layer handshake protocol* real NoC routers use
  between hops — the channel convention a flit travels under, not a
  router/topology.
- Minimal emulatable version: a `valid`/`ready` handshake (sender asserts
  `valid` and drives flit data; receiver asserts `ready` when able to
  accept; transfer happens on the cycle both are high) plus a small flit
  header (a type bit + a few data bits, sized to whatever pins a lane
  has). A credit-based variant (receiver pre-grants N credits, sender may
  send N flits before waiting for more) is a natural "v2" extension
  showing a different flow-control discipline on the same lane hardware.
- Fully expressible on the horizontal-microcode lane engine (§5.1/§5.5)
  with zero new hardware: a branch-cond of "sampled peer-pin == required
  level" looping to itself is the wait-for-ready/valid spin, `SHIFT_EN`
  drives the flit bit(s) out once that resolves, and the iteration
  counter covers the flit width — no new control-signal fields or
  hardware required, which is itself part of the point (the engine is
  general enough for something structurally unlike UART/SPI/I2C).
- **Chosen as the 4th/demo protocol referenced in §5.1** specifically
  because: (a) genuinely differentiated — none of the known competing
  entrants (§2) appear to be emulating anything interconnect-flavored;
  (b) it directly demonstrates the judged criterion (flexibility) with a
  protocol class conceptually unlike the three required serial buses;
  (c) optionally, both lanes can cooperate — lane 0 and lane 1 each
  emulate one input port of a toy 2-input/1-output router arbitrating for
  a shared output — showing the two lanes are a genuinely programmable
  fabric, not just two independent protocol slots.
- Honesty note for the eventual writeup: this emulates link-layer
  handshake *semantics*, not a production flit width or a real
  multi-radix router — scope it explicitly as that, same standard as
  every other protocol section in this doc.

## 4. Verification approach (cocotb 2.x + Icarus Verilog)

- Existing `cocotbext-uart/spi/i2c` packages were written for cocotb 1.x
  and are confirmed broken on 2.x in several cases (removed `BaseClock`,
  `cocotb.binary`, etc.). **Treat as unreliable for this stack** — hand-roll
  simple `Timer`-based bit-driving test coroutines instead, which is also
  what most real TT cocotb testbenches actually do.
- Icarus-specific gotcha: sampling a signal immediately after
  `RisingEdge(clk)` can return the stale pre-edge value. Fix: `await
  ReadOnly()` before sampling, or sample on the following edge instead.
- Standard test strategy: external loopback (TX wired to RX in the test
  harness) + randomized byte/frame testing against a Python scoreboard
  model, plus protocol-specific corner cases:
  - UART: framing errors, break condition, parity error injection,
    back-to-back bytes with no idle gap.
  - SPI: all 4 CPOL/CPHA combinations, CS timing vs. clock edges,
    multi-byte bursts with CS held low.
  - I2C: clock stretching, arbitration loss, NACK on address/data,
    repeated-START.
  - JTAG (if built): full TAP traversal, IDCODE/BYPASS correctness.
  - USB low-speed (if built): bit-stuff insertion/removal on long runs of
    1s, SYNC/EOP detection timing, CRC5/CRC16 correctness, tolerance to
    host clock jitter.
  - Ethernet 10BASE-T (if built): Manchester encode/decode round-trip,
    preamble/SFD alignment, CRC32 correctness, frame length boundaries
    (64/1518 bytes).

### 4.1 Verification-methodology novelty angle (golden-table interpreter)

Jane Street's post explicitly says it values "novel approaches to design
and verification methodology," not just the architecture itself. Two
pieces, chosen after researching `JoshuaShunk`'s 5-gate pipeline (§2)
without copying all of it (we don't have their time budget):

- **Golden-table interpreter as the cocotb oracle.** Rather than hand-
  writing a bespoke Python reference model per protocol (the standard
  approach, and what §4's per-protocol scoreboard list above already
  describes), write one small Python interpreter that executes the exact
  same 29-bit horizontal-microcode table (§5.5) the RTL is loaded with,
  cycle-for-cycle: same `PIN_OUT`/`PIN_OE` semantics, same hold/iteration
  counters, same branch conditions. cocotb drives both the RTL and this
  interpreter from the same loaded table every test, and checks pin-level
  output cycle-for-cycle. This means test coverage for *any* protocol the
  on-chip compiler (§5.1) can generate — including ones invented after
  tapeout — is automatic: no new Python model has to be hand-written per
  protocol, only a new table has to be generated. This is a direct,
  literal demonstration of the reprogrammability claim being judged: the
  verification scales with it for free, not just the architecture.
- **Formal checks on the engine core (stretch, if time allows).**
  `JoshuaShunk`'s use of SymbiYosys for formal property proving on a
  small, regular control datapath is realistic to adapt narrowly: the
  horizontal-microcode engine's hold-counter/iteration-counter/branch
  logic is small and combinational-regular enough to state properties
  like "the hold counter never double-decrements," "a branch always lands
  in `[0,15]`," or "PIN_OE never floats on a cycle `SHIFT_EN` is also
  asserted for that pin" as SVA-style assertions and prove them with
  SymbiYosys, rather than only testing them. Not committing to MCY
  mutation testing or EQY equivalence checking (§2) — those pay off on a
  team/timeline we don't have — but one or two proven properties on the
  core engine is a genuine, low-cost instance of "novel verification
  methodology" beyond cocotb testing alone.

## 5. Architecture decision — RESOLVED

Fixed-FSM-per-protocol was rejected (not reprogrammable by construction,
fails Jane Street's stated main judging criterion). A literal "GPU-like,
every core a full RISC-V core" was also rejected — see §5.2 for why, with
real numbers. The resolved architecture is a synthesis of both ideas:

### 5.1 Final architecture: RISC-V host + reprogrammable sequencer lanes

- **Host core — SERV** (bit-serial RV32I), reused as licensed open-source
  IP. This is infrastructure, not the judged innovation: SERV is
  well-known, permissively-licensed, and has existing TT/ASIC synthesis
  precedent (bitlog.it roundup: 0.0296mm² at 65nm; FPGA 125–198 LUTs
  minimal). Reusing it is standard ASIC practice — the original/judged
  work is the sequencer lane architecture, the protocol programs, and the
  verification methodology, not the CPU itself. This is a different
  situation from not copying PivotVLSI's architecture, which was about not
  copying the actual protocol-emulation approach being judged.
- **Firmware — small fixed ROM, two jobs, the second being where our real
  novelty lives:**
  1. A bootloader/dispatcher: receives command bytes over `ui_in`; on a
     "load program" command, writes subsequent bytes into the addressed
     lane's instruction memory directly (raw microcode load path, always
     available as the baseline mechanism).
  2. **An on-chip compiler**, not just a library of canned programs: SERV
     accepts a *compact declarative protocol descriptor* (e.g. UART's
     `{baud_divisor, data_bits, parity_mode, stop_bits}`, SPI's
     `{cpol, cpha, clk_divisor}`, I2C's `{clk_divisor}`) over `ui_in` and
     computes the expanded 16-entry microcode table (§5.5) for the
     addressed lane at runtime, writing it directly into that lane's
     instruction RAM. A library of pre-computed UART/SPI/I2C/NoC-link
     tables (see §3's NoC-link subsection) still ships in ROM as a fast
     path / fallback, but the compiler is the thing actually exercising
     having a real CPU on-die. This is the single differentiator none of
     the competing entrants investigated so far (§2) have: both
     `Raghuveer22` and `JoshuaShunk` require an external, smart host to
     either stream a byte-strobe load sequence or configure hardware
     blocks one register at a time — neither has anything *on the chip*
     that turns a short parameter set into a program. See §4's
     verification-methodology update for how this also drives test
     coverage up, not just architecture novelty.
  - Why this resolves "how is this really reprogrammable if firmware is a
    fixed ROM": the ROM never changes, but its only real job is acting as
    a bootloader *and compiler* targeting genuinely writable memory (the
    lane instruction RAMs) — protocol behavior stays fully rewritable
    post-fab even though the supervisor code isn't. No
    bootloader-for-the-bootloader problem.
- **N=2 sequencer lanes for v1**, each a **horizontal-microcode engine**
  (Wilkes-style: every instruction-word bit drives exactly one control
  signal directly — pin levels, pin direction, shift/sample enables,
  branch condition and target, delay/iteration counters — with no
  opcode or instruction decoder at all). This replaces the earlier
  PIO-vocabulary design (ISR/OSR, X/Y, SET/WAIT/OUT/IN/JMP) after it was
  flagged as a near-verbatim reskin of RP2040 PIO and then independently
  confirmed as a dead end for novelty by finding `Raghuveer22` had already
  built a more complete instance of exactly that mechanism (§2). Full
  field-by-field encoding is in §5.5. Identical hardware per lane,
  independently loadable and runnable. This is what makes "GPU-like"
  literally accurate: one general host dispatching work into multiple
  simple parallel execution units — the correct GPU analogy (command
  processor + shader lanes), not "every lane is a general CPU." More
  lanes is an explicit stretch goal once v1 closes timing, not a
  day-one commitment.
- **Bus:** SERV's memory bus maps each lane's instruction-memory write
  port + control/status registers into the address space, plus an MMIO
  region for `ui_in`/`uo_out`/`uio` control bits — standard memory-mapped
  peripheral pattern, matching the shape SERV's own reference SoC already
  uses (follows precedent rather than inventing a bus protocol).
- **Pin budget (first pass, still tunable):** a couple of `uio` bits as
  global control (`cmd_valid` in, `resp_ready` out — needed since
  `ui_in`/`uo_out` need a strobe rather than being sampled every cycle);
  `ui_in`/`uo_out` become the command/data byte bus for both
  program-loading and runtime TX/RX bytes; remaining `uio` pins split
  across the two lanes for protocol signal pins, likely asymmetric (one
  lane gets 4 pins to cover SPI's worst case, the other 2–3 for
  UART/I2C — not every lane needs every protocol's full pin count at once).

### 5.2 Why "every core is a full RISC-V core" (literal GPU-like) was rejected

Grounded against the confirmed **8×4 tile ≈ 32,000-cell** budget (was 6×4/24K before the Nov 9 update; ratios below slightly improve):

| Core | Real synthesized size | % of entire 24K-cell budget |
|---|---|---|
| PicoRV32 (minimal RV32I) | 9,400–15,800 cells in real OpenLane/Sky130 physical-design runs | **40–65% for ONE core** |
| zero-riscy / micro-riscy (PULP) | 12,000–19,000 gate-equivalents | **50–80% for ONE core** |
| SERV (bit-serial RV32I) | ~125–198 LUTs FPGA, 0.0296mm² at 65nm — smallest by far | plausibly fits multiple, but... |

SERV's smallness comes from being bit-serial — **1 bit processed per
clock cycle**, so each 32-bit instruction costs ~32+ cycles minimum. An
array of SERV cores each running software GPIO-toggling loops would be
~30x+ slower per core than normal, on top of reintroducing exactly the
jitter problem §3 already flags for UART RX ("a naive design has zero
margin against clock mismatch or jitter" — true of software polling loops
without dedicated oversampling hardware). PicoRV32/zero-riscy-class cores
fail on area alone before timing is even considered — one core already
consumes 40–80% of the *entire* budget.

Separately: "GPU-like" implies data-parallel (SIMD/SIMT) execution — many
identical lanes processing *different data* through the *same program* in
lockstep. Protocol emulation isn't data-parallel: bit-banging UART and
bit-banging SPI are different control programs with different timing, not
the same kernel over different data. "Multiple independent cores, one per
protocol" is MIMD, not SIMT/GPU — closer to what PivotVLSI already did
(4 independent CPUs) than to an actual GPU. §5.1's host+lanes design is
the version of "GPU-like" that's both literally accurate (command
processor + simple parallel execution lanes) and area-feasible.

### 5.3 Open risk — RESOLVED as a pure PDK fact

Program memory (firmware ROM, SERV's data RAM, each lane's instruction
RAM) needs to either synthesize cleanly from standard cells at whatever
small sizes we land on, or use an SRAM/ROM macro if IHP sg13g2 has one
available through LibreLane. Not hypothetical: Jane Street's own
competition post specifically points at "example SRAM implementations" as
reference material — a strong signal entrants are expected to hit exactly
this question.

Status update: fully resolved, not just de-risked. §5.4 already found
precedent (ZIRH-2 on our exact PDK, plus serv_soc_wb/Subservient) of SERV
being integrated with RAM/ROM through a real ASIC/TT flow. §2's
investigation of `JoshuaShunk/protocol-emulator-asic` then surfaced the
actual answer as a named PDK fact: **real IHP SRAM macros are available
through the CMOS5L→SG13G2 symlink** —
`RM_IHPSG13_1P_64x16_c2`, `RM_IHPSG13_1P_256x8_c3_bm_bist`,
`RM_IHPSG13_1P_256x16_c2_bm_bist`, `RM_IHPSG13_1P_512x16_c2_bm_bist`,
`RM_IHPSG13_1P_1024x16_c2_bm_bist`. The `64x16` macro alone comfortably
covers a 16-entry lane microcode table (§5.5); `256x8`/`256x16` cover
SERV's scratch RAM and firmware ROM sizing. Remaining work is just
picking which macro fits which block and wiring it through LibreLane's
macro-hardening flow — no longer an open unknown, no originality concern
(it's a PDK-provided primitive available to every entrant).

**Explicitly declined, for the record (from the same JoshuaShunk
investigation):** their Time-to-Digital-Converter sub-cycle timing
technique and their SUMP/sigrok-compatible capture unit are both real and
well-executed, but out of scope for us — see §2 for the reasoning. Not
re-litigating this later if it resurfaces as "should we add TDC/capture":
the answer is no, time is better spent on the core engine and
verification methodology.

### 5.4 SERV core reference

Researched in response to "SERV?" — captured here so the facts don't need
re-deriving later.

**What it is:** a bit-serial RV32I RISC-V core by Olof Kindgren
(serv.readthedocs.io / github.com/olofk/serv). "Bit-serial" means the ALU
and datapath are 1 bit wide — every 32-bit operation is processed 1 bit
per clock, so each instruction costs roughly 32+ clock cycles instead of
1. This is the entire size trick: almost all of a normal CPU's area is
the width of its datapath (32 parallel bit-slices); SERV collapses that
to a single bit-slice reused 32 times per op, at the cost of throughput.

**License:** ISC (permissive, GDS-compatible, no copyleft concerns for a
tapeout submission).

**ISA/config:** RV32I base, with optional M (multiply/divide) and C
(compressed instructions) extensions, plus optional Zicsr. For this
project the base RV32I-only configuration is almost certainly right —
the host core's job is orchestration/program-loading, not compute, so
M/C would just be area spent on throughput we don't need.

**Size:** ~2.1k gate-equivalents; ~125–198 LUTs on FPGA depending on
config; ~0.0296 mm² at 65nm in published figures. Smallest real RV32I
implementation by a wide margin — this is *why* SERV (not PicoRV32 or
zero-riscy, both rejected in §5.2 on area grounds) is the one RISC-V core
that actually fits our ~24K-cell budget alongside the sequencer lanes and
still leaves room for them.

**Bus interface — important gotcha:** despite executing bit-serially
internally, SERV's *external* memory/peripheral interface is a normal
word-wide Wishbone-like bus (`cyc`/`ack` handshake; notably no `stb`
signal, unlike classic Wishbone). This means our SERV-to-lane-registers
interconnect can be a conventional single-cycle-ack memory-mapped
peripheral bus — no bit-serial leakage into the bus protocol itself.
**Gotcha:** `ack` must never be asserted before SERV raises `cyc` — doing
so is explicitly called out as a common integration mistake in SERV's own
docs/precedent projects.

**Integration precedent (the big new finding):**
- **Servant / Servile / Subservient** — Kindgren's own reference SoCs
  wrapping a SERV core around a shared SRAM that serves as both register
  file and instruction/data memory. Subservient in particular is explicitly
  ASIC/tapeout-oriented (vs. Servant/Servile being more FPGA-dev-focused) —
  directly relevant precedent for how to structure our SERV + lane-RAM
  integration and for the §5.3 memory question.
- **ZIRH-2** — a real Tiny Tapeout chip built on **IHP SG13G2, our exact
  target PDK**. Direct proof SERV has already been taken through
  RTL-to-GDS on this specific process. This is the single strongest piece
  of evidence that our architecture is physically realizable in the time
  we have.
- **serv_soc_wb** — another SERV SoC integration, built on GF180mcu/sky130
  (different PDKs, but further confirms the Wishbone-style wrapper pattern
  is the standard, well-trodden way to integrate SERV).

**Other practical notes:** standard RISC-V GCC toolchain (riscv32-unknown-elf-gcc
or similar) compiles for it normally — no custom compiler needed since
it's a real RV32I implementation, just executed unusually internally. No
debug support (no JTAG/DM) — matters for our own bring-up/bug-hunting
plan, not for protocol-emulation functionality. Illegal instructions are
undefined behavior (no trap-and-diagnose safety net) — worth keeping in
mind if a buggy loaded "program" byte stream could ever reach SERV's own
instruction fetch (it shouldn't, in our architecture — SERV runs fixed
firmware; only the *sequencer lanes* run user-loaded programs — but worth
stating explicitly as a reason that split matters). Zero radiation
hardening — irrelevant for this competition, noted only for completeness.

### 5.5 Finalized v1 parameters — the solid, buildable solution

Consolidates every open parameter from §5.1 plus everything worth keeping
from the concept-fit checks run across several turns (NoC, compute-in-
memory, out-of-order execution, hardware accelerators, systolic arrays).
This is the version to actually start writing RTL against — treat the
numeric details as a confident first pass, refinable once real RTL/
simulation pushes back, not frozen fact.

**Lane count:** N=2 for v1; N=3 is pin-feasible as a stretch (see revised pin map).

**Pin map (all 24 TT pins assigned) — REVISED 2026-11-13:**

Problem found: the original map (byte-wide `ui_in`/`uo_out` host buses +
2 handshake + 6 lane pins on `uio`) left no room for a third lane. Host
traffic is tiny (a 464-bit lane table is only ~116 nibbles), so the host bus
does not need to be 8+8 wide.
- `ui_in[3:0]` — host-to-chip **nibble** bus; `ui_in[4]` = `cmd_valid`.
- `uo_out[3:0]` — chip-to-host nibble bus; `uo_out[4]` = `resp_valid`.
  (Bytes travel as two nibbles, high first; firmware handles framing.)
- Freed for lanes: `ui_in[7:5]` (3 input-only), `uo_out[7:5]` (3 output-only),
  `uio[7:0]` (8 bidirectional) = **14 lane-capable pins**.
- **Pin crossbar:** a small per-physical-pin source-select register (set by
  SERV over the bus) routes any lane's pin to any lane-capable physical pin,
  subject to direction: sampled-only signals may use input-only pins,
  driven-never-released signals may use output-only pins, open-drain/
  bidirectional signals (I2C SDA/SCL) must use `uio`. Cost: one small mux per
  physical pin (~14 muxes), cheap.
- Budget: 3 lanes x 4 pins = 12 <= 14, so **N=3 lanes is now pin-feasible**
  (N=2 remains the v1 baseline; 3rd lane is the stretch). 4 lanes would need
  <=3 pins per lane.
- Lane selection, start/stop, status (per-lane busy/done bits) stay encoded
  as command values, not pins.
- Unverified: the demo board's RP2350 wiring/Pmod constraints on which
  physical pins are conveniently reachable; check the Tiny Tapeout demo-board
  pinout before freezing.

**SERV bus address map (byte-addressed, first-pass sketch):**

| Range | Purpose |
|---|---|
| `0x0000–0x0FFF` | Firmware ROM (bootloader + protocol-program library) |
| `0x1000–0x1FFF` | SERV scratch/data RAM |
| `0x2000–0x20FF` | Lane 0: control/status reg + `TICK_DIV` (16-bit) + instruction-memory write port + address pointer |
| `0x2100–0x21FF` | Lane 1: same layout |
| `0x2200–0x22FF` | **SRAM-LUT assist block** (§5.6): table-load window, data-in, result/seed regs. Backs programmable-polynomial CRC and line-decode tables |
| `0x2300–0x23FF` | MMIO mirror of the external `ui_in`/`uo_out`/`cmd_valid`/`resp_valid` handshake, so SERV's bus transactions become the externally-visible protocol |

Reserving the `0x2200` range now (even though the LUT block may not be built
until Phase 3+) avoids renumbering the rest of the map later.

**Lane engine encoding — horizontal microcode (replaces the earlier
PIO-vocabulary ISA).  NOTE (2026-11-13): the field layout in this section is
the design-time sketch; the IMPLEMENTED and verified encoding is the 32-bit
word in `docs/lane_spec.md` (adds KEEP pin state, parity slot, FIFO pop/push,
13 conditions, pin complement):**

Why this replaced the original design: the first-pass lane ISA (ISR/OSR
shift registers, X/Y scratch registers, SET/WAIT/OUT/IN/JMP/PUSHPULL
opcodes, 32-entry shared instruction memory, side-set) was flagged as a
near-verbatim reskin of RP2040 PIO's actual architecture-manual
vocabulary — not just "PIO-inspired." Two replacement candidates
(table-driven Mealy-FSM executor; the horizontal microcode below) were
researched before picking one, and the research itself turned up
extensive prior art for *both*: Renesas GreenPAK ASM (shipping product,
OTP state-machine macrocell), US5386518A (1994), US6327508B1 (2001),
US20060015709A1 (2006), **US20150074375A1** (2015, CAM-based
reconfigurable protocol table — matches the table-driven-FSM candidate
almost field-for-field), and TR-FSM (Glaser et al., ACM TRETS 2011).
Separately, `Raghuveer22` (§2) turned out to have already built a fuller
instance of the *other* candidate's close cousin (classic vertical PIO
ISA) than our own first draft. **Conclusion drawn from this: no lane
mechanism in this design space wins on mechanism-novelty alone** — that
space is genuinely exhausted between patents, a 2011 peer-reviewed
architecture, a shipping commercial part, and now two live competitors.
The horizontal-microcode form below is kept anyway because (a) it is
measurably the least PIO-like in actual encoding shape — there is no
opcode, no decoder, no mnemonic vocabulary to accidentally reconverge on,
every bit is a direct control signal, which is the 1951 Wilkes
horizontal-microprogramming idea rather than any instruction-set design
at all — and (b) it is the cheapest of the researched options to build
and formally verify (§4), which matters more than chasing mechanism
novelty now that §2's research shows that race is already lost either way.
Novelty effort is spent instead on what wraps around this engine: the
on-chip compiler (§5.1) and the verification methodology (§4).

**Instruction memory:** 16 entries × 29-bit word per lane (vs. the
earlier 32×16-bit PIO-style draft — roughly area-neutral: wider words,
fewer entries, no decoder logic to offset the width). 16 entries is
enough for every required protocol's steady-state loop body (UART 8N1 is
4 steps; SPI mode 0 is 2 steps + loop; I2C's start/address/ack/stop
sequence is the longest at ~10–12 steps) — the on-chip compiler (§5.1)
generates whichever subset of 16 a given descriptor needs.

**Per-lane tick divider (added 2026-11-13, fixes a field-width bug):** `IMM`
is only 8 bits, so a step could hold at most 255 clocks, but a 115200-baud bit
at 60 MHz is ~521 clocks. Fix: each lane has a 16-bit `TICK_DIV` register
(memory-mapped in the lane's `0x2000`/`0x2100` window, written by SERV). One
lane tick = `TICK_DIV` clocks; the hold counter counts ticks. Max hold =
255 ticks x 65,535 clocks, far more than needed. Examples at 60 MHz: UART
115200 -> `TICK_DIV`=521, hold=1 tick per bit; RX mid-bit sampling ->
`TICK_DIV`=260 (half bit), hold=1 tick to the middle then 2 per bit; SPI/I2C ->
`TICK_DIV` set so Tlo/Thi are a few ticks. `TICK_DIV`=1 gives clock-exact
steps for fast protocols (USB-LS ~40 clocks/bit, Ethernet ~6). The on-chip
generator and assembler both compute `TICK_DIV` from the descriptor.

**Word fields (29 bits total, every bit a direct control signal):**

| Field | Width | Meaning |
|---|---|---|
| `PIN_OUT[3:0]` | 4 | Static level to drive on each of this lane's protocol pins this step (lane 0: 4 pins; lane 1: low 2 bits used, §5.5 pin map) |
| `PIN_OE[3:0]` | 4 | Per-pin drive-enable this step: 1 = actively drive `PIN_OUT`'s level, 0 = release to Z (open-drain pull/release — the §2-documented `uio_oe` toggling requirement is structural here, not something that can be accidentally hard-coded) |
| `SHIFT_EN` | 1 | This step shifts the data shift register and drives the designated data pin from the new LSB/MSB instead of `PIN_OUT`'s static bit for that pin |
| `SHIFT_DIR` | 1 | 0 = shift right (LSB-first), 1 = shift left (MSB-first) |
| `SAMPLE_EN` | 1 | Capture the designated input pin into the capture shift register this step |
| `HOLD_LOAD` | 1 | Reload the hardware hold-duration counter from `IMM[7:0]` at step entry (real-time timing: how many **lane ticks** this step's pin levels last; one tick = `TICK_DIV` clocks, see below); 0 = single-cycle step. Decrement and pc-stall while counting down is automatic hardware behavior, not a programmer-visible branch — a generic feature of horizontal microprogramming, not specific to this or any other bit-banging design |
| `ITER_LOAD` | 1 | Reload the 4-bit iteration counter from `IMM[3:0]` at step entry (e.g. loaded with 8 for a byte loop) |
| `ITER_DEC` | 1 | Decrement the iteration counter this step |
| `BRANCH_COND[2:0]` | 3 | `0`=fall through (pc+1) · `1`=unconditional jump to `BRANCH_ADDR` · `2`=branch if iteration counter != 0 · `3`=branch if iteration counter == 0 · `4`=branch if sampled input pin == 1 · `5`=branch if sampled input pin == 0 · `6`,`7` reserved. (Conditions 4/5 branching to self is how a WAIT-for-peer stall is built — e.g. I2C clock-stretch polling, or NoC-link ready/valid — without a dedicated wait opcode.) |
| `BRANCH_ADDR[3:0]` | 4 | Target address, exactly covers the 16-entry memory |
| `IMM[7:0]` | 8 | Shared immediate: hold-duration value when `HOLD_LOAD` set, iteration count (low 4 bits) when `ITER_LOAD` set |

Worked sketch, UART TX (4 steps, matches the 4-step PIO-equivalent
program's shape but with no opcodes): step 0 drives the start bit
(`PIN_OUT`=0, `PIN_OE`=1, `HOLD_LOAD` with `IMM`=bit-time count,
`ITER_LOAD` with `IMM[3:0]`=8, branch always to step 1); step 1
(`SHIFT_EN`, `HOLD_LOAD` same bit-time, `ITER_DEC`, `BRANCH_COND`=2
branching back to itself while the iteration counter is nonzero); step 2
drives the stop bit (`PIN_OUT`=1, hold one bit-time); step 3 is the
fall-through idle (`BRANCH_COND`=0, pins held). I2C's clock-stretch poll
and the NoC-link ready/valid wait (§3) both use `BRANCH_COND`∈{4,5}
looping to the current address exactly the same way, with `SAMPLE_EN`
reading back the self-driven open-drain line — the same read-back
discipline §3's I2C notes already require.

Exact field widths are a confident first pass, not frozen — expect
adjustment once real UART/SPI/I2C/NoC-link tables are generated by the
on-chip compiler and some field proves too narrow (I2C's longer sequence
is the most likely to need more than 16 entries, in which case either the
memory grows to 24–32 entries or the compiler folds repeated sub-sequences
via more aggressive branching).

**Concept-fit log — what's deliberately *not* in this design, and why**
(consolidated from the checks run this session, so the reasoning doesn't
need re-deriving):

| Concept | Verdict | Reason |
|---|---|---|
| NoC as the SERV↔lane interconnect | Rejected | Only 3 agents total; a NoC's benefit over a shared bus only shows up at ~8–16+ nodes. Router buffering/VC area would be pure waste. |
| NoC as a protocol to *emulate* | **Adopted** | Repurposed as the 4th/demo protocol — see §3's new subsection. Differentiated, expressible on the horizontal-microcode engine with zero new hardware. |
| Compute-in-memory (bitline/analog) | Rejected | Needs bitline access or modified bit-cells; the IHP `RM_IHPSG13_*` macros are hardened black boxes (address/data/WE pins only). **LUT-style memory compute is adopted instead — see §5.6.** Also a workload mismatch: no bulk numeric computation anywhere in protocol emulation. |
| CIM design *principle* (compute near storage) | **Already present** | The lane engine's data/capture shift registers (driven by `SHIFT_EN`/`SAMPLE_EN`, §5.5) already combine storage and the shift/sample op in one element — same lineage as CIM, at conventional-flip-flop scale. One line of credit, not a feature. |
| CIM-style CAM (address filter) | Backlog, optional | Small CAMs synthesize fine from flip-flops+XOR+OR — genuinely buildable — but only useful if a multi-address-filtering demo (e.g. I2C/CAN address match) gets prioritized. Not v1. |
| Out-of-order execution (SERV core) | Rejected | Undefined on a bit-serial core (no instruction width to reorder within); the latency-hiding problem OoO solves is already solved by coarse-grained decoupling (host never blocks on lane timing, by construction). |
| Out-of-order *completion visibility* | **Adopted** | Per-lane busy/done bits in the status-readback byte, above — free, no hardware cost. |
| "GPU-like" literal (every lane a RISC-V core) | Rejected | §5.2 — PicoRV32/zero-riscy cost 40–80% of the entire budget for one core. |
| Hardware accelerator (host offloads to dedicated datapath) | **Already the core architecture** | This is what SERV+lanes *is* — named explicitly here so the design's own category is on record, not just implied. |
| CRC assist block | **Adopted — now SRAM-LUT based, §5.6** (LFSR kept only as fallback) | ~100–150 cells for CRC32, smaller for CRC16/CRC5; needed because the horizontal-microcode engine has no XOR/polynomial-division primitive and the 16-entry table can't afford software bit-at-a-time division. Address slot reserved now (`0x2200`), built in Phase 3+ only if USB-LS/Ethernet stretch goals are pursued. Generalizes to a principle (confirmed by `JoshuaShunk`, §2): pair a small general engine with named fixed-function assist blocks for the few things a minimal engine genuinely can't afford, rather than growing the engine to do everything. |
| Systolic array | Rejected | Targets regular numeric dataflow (matrix multiply/convolution/FIR) — zero such workload anywhere in protocol emulation, and no area left for even one PE-row after SERV+lanes+CRC slot. |
| Lane-mechanism novelty (PIO-vertical-ISA, table-driven-FSM, or any variant) | **Rejected as a novelty target** | §5.5: both researched replacement candidates for the original PIO-vocabulary ISA turned out to have their own deep prior art (patents back to 1994, a 2011 peer-reviewed architecture, a shipping commercial part), and `Raghuveer22` (§2) independently built a more complete vertical-PIO-ISA than our own first draft. Kept the horizontal-microcode form anyway for cost/verifiability, not novelty — see below for where novelty effort actually goes. |
| On-chip protocol-descriptor compiler (SERV compiles a lane table at runtime, §5.1) | **Adopted — primary novelty claim** | Neither `Raghuveer22` (external byte-strobe host) nor `JoshuaShunk` (external UART host, fixed-cycle hardware) has any on-die compilation step. Having a real CPU on-die and using it for this, instead of just as a smarter bootloader, is the one structural thing found so far that nobody else is doing. |
| Verification methodology as the secondary novelty claim | **Adopted** | See §4's update — a golden-table Python interpreter as the cocotb oracle, scaling automatically with reprogrammability claims, plus (optionally) SymbiYosys formal checks on the engine's branch/hold logic, following `JoshuaShunk`'s lead (§2) without copying their full 5-gate pipeline. Directly serves Jane Street's stated interest in "novel approaches to... verification methodology." |

This table is the honest, load-bearing answer to "what's the
architecture": not a single buzzword, but a small, deliberately-scoped
set of choices, each justified against the actual constraints (24K-cell
budget, 24-pin budget, bit-serial-control workload, 72-day clock) rather
than against what sounds impressive.

### 5.6 SRAM-as-LUT assist block (adopted 2026-11-13)

Question asked: can the SRAM macros be used for compute? True compute-in-memory
(multi-wordline bitline sensing) is impossible on hardened IHP macros, and
bitline compute on plain 6T cells risks read-disturb flips. What *is* valid and
well documented is **memory-based computing via lookup tables**: store
precomputed answers, index with the input (LUT-based PIM, arXiv 2311.10581;
bitline-computing-free LUT engines, MICRO-53 738300a088; table-driven CRC).

Uses, in priority order:
1. **Programmable-polynomial CRC.** 256-entry table indexed by the outgoing
   byte, XORed into the CRC register. Any polynomial (CRC5/CRC16/CRC32) by
   loading a different table; SERV computes the table at boot (reuses the
   on-chip-generator idea, §5.1). Wins on *programmability*, not area: a fixed
   LFSR is ~100-150 cells, smaller than a macro.
2. **Line-decode tables.** Manchester / NRZI / bit-stuff detection as small
   LUTs indexed by recent samples, loaded per protocol. Serves the post's
   "more line coding, CRC, clock recovery on-chip is better" for USB/Ethernet.
3. **Lane microcode store** (plain memory use, not compute). Only worth it if
   LEF area beats flops: smallest IHP macro is 64x16 vs 16x29 flops.

**Verified against the IHP Open-PDK `sg13g2_sram` LEF/Liberty/datasheet
(2026-11-13):**

| Item | Fact |
|---|---|
| Read timing | 1-cycle access; clk->DOUT ~5.0 ns slow corner (1.08V/125C), ~3.0 ns typical; min clk pulse 0.4 ns. Fits easily in a 16.7 ns (60 MHz) period |
| `RM_IHPSG13_1P_64x16_c2` | 236.8 x 64.36 um = 15,240 um2 (~half a tile); ports A_ADDR[5:0], A_DIN[15:0], A_MEN, A_REN, A_WEN, A_CLK, A_DLY, A_DOUT[15:0]; no bit-mask |
| `RM_IHPSG13_1P_256x16_c2_bm_bist` | 236.8 x 118.78 um = 28,127 um2 (~1 tile); adds A_BM[15:0] bit-mask and A_BIST_* pins |
| Rules | `A_DLY` must be tied to 1; read = MEN&REN, write = MEN&WEN, both = write-through; DOUT is not tri-state |
| Power | VDD, VSS, VDDARRAY pins all on Metal4 (needs a macro PDN grid in LibreLane) |
| Tile | ~202 x 155 um (~31,300 um2) so both macros fit easily in 32 tiles |

**Decisions:**
- **Adopted:** SRAM-LUT assist block at `0x2200`. CRC16/CRC5 table = one 256x16
  macro; CRC32 table (256x32) = two 256x16 macros. Line-decode tables share the
  same macro(s) via address-range partitioning.
- **Rejected:** lane microcode in SRAM. 16x29 would need two 64x16 macros
  (~30,000 um2), more than ~464 flip-flops; keep microcode in flops.
- **Lane interaction:** read data arrives one cycle after the address, so the
  engine must issue the LUT address one step before the step that consumes it
  (compiler/assembler schedules this).

Still unverified (needs a real flow run, not docs): that the Tiny Tapeout
precheck accepts our exact LibreLane macro-placement/PDN config. Test this as
soon as the first RTL with a macro exists. Ken Pettit's walkthrough (linked
from the official post) should be read for the config details.

## 6. RTL-to-GDS setup — decision: Path A (CI-driven)

Chosen approach: let `.github/workflows/gds.yaml` (already present, using
`TinyTapeout/tt-gds-action@ttihp26b` with `pdk: ihp-sg13g2`) run the full
synthesis → place-and-route → STA → GDS flow on every push, instead of
running LibreLane locally via the devcontainer.

Why: zero local Docker/PDK setup required, matches what Jane Street's
judges will see, and sidesteps the local blocker hit twice already —
Docker Desktop daemon not running (`.docker/run/docker.sock` missing) plus
tight local disk (12Gi free, LibreLane+PDK image is multi-GB). Local
LibreLane (devcontainer or TT's no-Docker venv-based local-hardening guide)
stays available as a fallback for fast iteration on a specific timing
violation, but CI is the primary loop.

### 6.1 Automated setup script

`scripts/setup-gds-path-a.sh` automates everything below that's
automatable. Run it from the repo root:

```bash
bash scripts/setup-gds-path-a.sh
# or, equivalently (it has no `exit` calls, so sourcing is safe too):
source scripts/setup-gds-path-a.sh
```

What it does on each run (idempotent — safe to re-run anytime, e.g. after
adding a new protocol's RTL):
1. Confirms `.github/workflows/gds.yaml` exists.
2. If no git remote `origin` is set: with `gh` CLI installed + authenticated,
   interactively offers to `gh repo create --source=. --remote=origin --push`;
   otherwise prints the manual `git remote add` / `git push -u` commands.
3. If a remote exists and `gh` is authenticated: enables GitHub Pages
   (`build_type=workflow`) via the API so the `viewer` job can publish;
   otherwise prints the manual Settings → Pages steps.
4. Greps `info.yaml` for blank/default fields (`title`, `author`,
   `top_module` still `"tt_um_example"`, `tiles` still `"1x1"`,
   `source_files` still only `project.v`) and flags each as `[todo]`.
5. Prints `test/Makefile`'s `PROJECT_SOURCES` so it can be eyeballed
   against `info.yaml`'s `source_files` — these two lists must match
   exactly and the template doesn't enforce that automatically.
6. Checks whether `src/project.v` still matches the stock template body
   and flags it as `[info]` if so (a CI run would just synthesize the
   stock adder, not real protocol RTL).

It does **not**: write the actual title/author/description text, choose
`tiles` size, write any RTL, or commit/push your own changes — those stay
manual/deliberate. Verified against this repo on 2026-11-03: correctly
flagged every real outstanding item (no remote, all `info.yaml` fields
blank, `gh` not installed on this machine, stock `project.v` still in
place).

### 6.2 Manual walkthrough (what the script is automating)

1. **Confirm the workflow exists** — `.github/workflows/gds.yaml` is
   already in the repo (`gds` → `precheck`/`gl_test`/`viewer` jobs via
   `TinyTapeout/tt-gds-action@ttihp26b`, `pdk: ihp-sg13g2`). Nothing to do
   here unless it's missing.
2. **Create/connect a GitHub remote** (repo currently has none — `origin`
   was removed when the template was cloned):
   ```bash
   gh repo create <name> --public --source=. --remote=origin --push
   # or, without gh:
   git remote add origin git@github.com:<you>/<repo>.git
   git push -u origin main
   ```
3. **Enable GitHub Pages** (required for the `viewer` job to publish the
   layout/results viewer): repo Settings → Pages → Build and deployment →
   Source: **GitHub Actions**. (Or via API: `gh api -X POST
   repos/<owner>/<repo>/pages -f build_type=workflow`.)
4. **Fill in `info.yaml`** at the repo root:
   - `title`, `author`, `discord` (optional), `description` — free text.
   - `top_module` — must start with `tt_um_` and be globally unique across
     all TT submissions; convention is to suffix your username, e.g.
     `tt_um_<username>_protocol_emulator`.
   - `clock_hz` — the clock frequency the design is meant to run at.
   - `tiles` — confirmed competition limit is **8×4** (§1); only increase
     from `1x1` once the design actually needs the area.
   - `source_files` — list every `.v` file added under `src/`, one per
     line, in build order.
   - `pinout` — document what each `ui[]`/`uo[]`/`uio[]` pin does; this
     feeds the auto-generated datasheet.
5. **Mirror the source list in `test/Makefile`** — `PROJECT_SOURCES` there
   must list the same files as `info.yaml`'s `source_files`. The template
   does not cross-check these automatically; a mismatch means cocotb tests
   and the GDS build see different RTL.
6. **Push** — any `git push` triggers the workflow. Watch the Actions tab:
   - `gds` — synthesis + place-and-route + STA (timing) reports.
   - `precheck` — TT's tapeout-legality checks.
   - `gl_test` — re-runs the cocotb suite against the post-P&R gate-level
     netlist (catches synthesis-introduced bugs sim-only testing can't).
   - `viewer` — publishes the layout viewer to GitHub Pages.
7. **Repeat per protocol** — re-run step 6 (and the script in §6.1) each
   time a new protocol's RTL lands in `src/`, rather than waiting until
   everything is done; timing/routing issues are cheaper to isolate one
   protocol at a time.

## 7. Toolchain, environment & process learnings

Things that broke or had to be worked around while setting this project
up, kept here so they don't get re-discovered the hard way later.

- **cocotb/Python version mismatch:** `test/requirements.txt` still pins
  `cocotb==2.0.1`, but that version is incompatible with Python 3.14 (the
  interpreter actually in use — confirmed `.venv` runs Python 3.14.3).
  The working `.venv` actually has **cocotb 2.1.0** installed, not what
  `requirements.txt` says. This is a live discrepancy: anyone (including
  CI, if it ever installs from `requirements.txt` rather than relying on
  the devcontainer's pre-baked environment) re-provisioning from that file
  as-is will hit the same incompatibility. **Open fix needed:** bump
  `test/requirements.txt` to `cocotb>=2.1.0` to match reality.
- **WebFetch blocked on `github.com`:** direct fetches to github.com URLs
  failed; the workaround was hitting `raw.githubusercontent.com` and
  `api.github.com` directly via `curl` through Bash instead. GitHub's
  code-search API additionally required auth (401 unauthenticated) — full
  repo tree listings were used instead to infer file existence (e.g.
  confirming no USB test files exist in a reference repo).
- **Docker/disk-space saga (unresolved):** the devcontainer build
  (LibreLane + IHP PDK image) first failed on image export because the
  disk was at 96% / 619MB free. Freed up to ~16GB free at the time; latest
  check shows ~12Gi available — workable but tight for a multi-GB
  LibreLane+PDK image. Separately and more fundamentally, **the Docker
  daemon itself is not running** on this machine — `docker info`/`docker
  ps` both fail with `dial unix .../docker.sock: connect: no such file or
  directory`, meaning Docker Desktop isn't started (the CLI/plugins are
  installed, the daemon isn't up). This is why Path A (CI-driven GDS, §6)
  was chosen over local LibreLane — it was blocked twice by this, not
  because CI is inherently better for iteration speed.
- **Toolchain otherwise confirmed working end-to-end:** stock
  `test/test.py` passes via `make` against the stock `project.v`; a Yosys
  synthesis check on the stock design came back clean at 34 cells. So
  sim + synth both work locally today — only the full LibreLane P&R flow
  is blocked locally (CI sidesteps this per §6).
- **Research/verification discipline:** earlier in this project, an
  unverified claim about pin-reuse being a stated Jane Street requirement
  turned out to be my own inference, not something Jane Street actually
  said — corrected after being asked to double-check. General lesson
  carried forward into how §1 of this doc is written: explicitly separate
  "confirmed from primary source" vs. "inferred" vs. "could not verify"
  rather than presenting inferences as facts.

## 8. Current repo status snapshot (as of 2026-11-08)

A point-in-time record of what's actually in the repo vs. what's still
open, so progress is easy to pick back up.

- **Git:** no remote configured (`origin` was removed when the template
  was cloned and never replaced — this is the #1 blocker for Path A, §6).
  Git log is still just the upstream `ttihp-verilog-template` history; no
  project-specific commits exist yet. Untracked right now: `docs/skill.md`
  (this file), `scripts/` (the setup-automation script), and
  `src/uart_tx.v`.
- **`src/uart_tx.v` — a loose end:** a UART transmitter module was written
  during an exploratory pass (before switching to concept-only
  discussion), but it was never wired into `project.v`, never tested, and
  predates resolving the architecture fork in §5. It should either be
  finished/tested/integrated once the architecture decision is made, or
  deleted if the eventual design supersedes it — leaving it as an unwired,
  untested file risks it being mistaken for working RTL later.
- **`src/project.v`:** still the stock template (`uo_out = ui_in +
  uio_in`). No real protocol RTL has shipped yet.
- **`info.yaml`:** entirely blank/default (`title`, `author`,
  `top_module`, `tiles`, `pinout` all unset) — confirmed again by running
  `scripts/setup-gds-path-a.sh`, §6.1.
- **Local environment:** `.venv` has a working cocotb 2.1.0 + pytest
  8.4.2/9.1.1 + cocotb-tools setup (see §7 for the version-pin
  discrepancy); stock cocotb test and Yosys synth both pass locally.
- **Architecture decision: RESOLVED** (§5) — RISC-V (SERV) host +
  2 reprogrammable **horizontal-microcode** sequencer lanes (§5.1/§5.5),
  host does orchestration/program-loading *and on-chip compilation* of
  protocol descriptors into lane microcode tables, never bit-banging
  itself. The earlier PIO-vocabulary lane ISA (ISR/OSR, X/Y,
  SET/WAIT/OUT/IN/JMP) was explicitly replaced — flagged as a
  near-verbatim RP2040 PIO reskin, confirmed as a dead end for novelty by
  researching two replacement candidates (both had deep prior art) and by
  finding a live competitor (`Raghuveer22`, §2) had already built a more
  complete instance of the vertical-PIO-ISA mechanism than our draft.
  **§5.5 finalizes** the pin map, address map, the 29-bit horizontal-
  microcode word encoding, per-lane status readback, the NoC-link 4th
  protocol choice, and a reserved-but-deferred CRC accelerator slot —
  this is the version to build RTL against. **§5.3's memory risk is now
  fully resolved** (named real IHP SRAM macros confirmed via
  `JoshuaShunk`'s investigation, §2) rather than merely de-risked.
  **§4.1 adds the verification-methodology novelty angle** (golden-table
  Python interpreter as the cocotb oracle; optional SymbiYosys formal
  checks on the engine core).
- **Still open / blocking real progress, in rough priority order:**
  1. Write the actual UART/SPI/I2C/NoC-link-handshake microcode tables
     against the §5.5 horizontal-microcode encoding (by hand first, to
     validate the field widths — the on-chip compiler in §5.1 that
     generates these from a descriptor at runtime is the subsequent,
     harder step, not the first one). Expect field widths to get
     adjusted once real tables are written (§5.5 flags I2C's longer
     sequence as the most likely to need more than 16 entries).
  2. Pick which named IHP SRAM macro (§5.3) backs which block (lane
     instruction tables, SERV scratch RAM, firmware ROM) and wire it
     through LibreLane's macro-hardening flow.
  3. Build the golden-table Python interpreter (§4.1) alongside the first
     microcode table, so the verification methodology and the engine
     design are validated together rather than verification being an
     afterthought.
  4. Get a GitHub remote set up (need a username/new repo) — blocks
     pushing, which blocks Path A entirely.
  5. Decide the fate of `src/uart_tx.v` — likely superseded by a UART
     *microcode table* for the sequencer lane rather than standalone RTL,
     but its bit-timing logic is still reusable reference.
  6. Fix the `cocotb` version pin in `test/requirements.txt`.
  7. Fill in `info.yaml` once there's real RTL to describe.
  8. (Deferred to Phase 3+, not blocking now) Build the SRAM-LUT assist block (§5.6)
     into the `0x2200` reserved address slot, only if USB-LS/Ethernet
     stretch goals are pursued. Explicitly declined for v1, for the
     record (§5.3/§2): JoshuaShunk's TDC fine-delay timing and
     SUMP-compatible capture unit — not worth the time against finishing
     the core engine and verification methodology.


## 9. Implementation log (2026-11-13) - what was actually built and proven

Everything below is in the repo and passes `scripts/run_all_tests.sh`.

* **Lane engine** (`src/lane.v`): 32-bit step words, 16 steps, zero-overhead
  stepping, tick divider, 4-deep TX/RX FIFOs, parity slot, KEEP pin state,
  open-drain data pin, complement pin. Spec: `docs/lane_spec.md`.
* **Design changes forced by writing real programs** (found by building, not
  by planning): (1) IMM cannot serve both hold and iter-load in one step, so
  programs use a 1-clock pre-step (or, for USB/Ethernet, the zero-overhead
  byte-boundary pop inside a bit step); (2) a step re-drives all pins, so a
  KEEP encoding (OUT=1,OE=0) was added (needed for I2C SDA/SCL); (3) SPI needs
  shift and sample in one step, so the parity slot moved to ITER_LOAD+ITER_DEC;
  (4) open-drain shifting needs the raw PIN_OE bit set; (5) a 1-clock gap per
  byte is fine for UART but breaks the USB/10BASE-T bit grid, hence the
  zero-overhead streamer.
* **Chip level** (`src/project.v`): nibble host interface (no SERV needed to
  operate it), 3 lanes, 14-pad crossbar (uio, ui_in[7:5], uo_out[7:5]),
  nibble-table CRC unit. The CRC table was cut from 256x32 (8K flops) to
  16x32 (512 flops) so no SRAM macro is needed; SRAM macros stay an option.
* **Toolchain**: assembler/disassembler, parameterised protocol programs.
* **Verification**: see `docs/verification.md` (golden-model comparison on
  random microcode, 26/26 mutants killed, independent protocol endpoints).
* **Area**: 13,729 cells / 0.264 mm2 (~26% of 8x4) before P&R.
* **SERV + on-chip generator DONE** (novelty claim #1): `fw/gen.c` (RV32I,
  no mul/div, 2,360 B) builds lane tables from a mailbox descriptor; 19
  variants verified identical to the Python assembler. Bus arbitration: host
  has priority, SERV uses idle bus cycles. Area with SERV: 26,271 cells /
  0.497 mm2 (~50% of 8x4) before P&R - tight, see docs/verification.md.
* **NOT done**: place-and-route and timing closure; gate-level simulation;
  USB/Ethernet receive paths (clock recovery); Ethernet needs an external
  PHY.

### 9.1 Protocol coverage extension (2026-11-13, later)
Added and verified (RTL + gate level): SPI slave, SPI LSB-first, UART break, JTAG,
SWD, CAN with arbitration, 1-Wire. One RTL change: COND 13 now compares the
*sample* pin (not the data pin) with the last driven bit, enabling CAN's separate
RX pin; identical for I2C. Not implemented: I2C target (16-step table limit),
USB/Ethernet RX. Full matrix: `docs/protocol_coverage.md`.
Later still: 9-bit UART, SWD JTAG-to-SWD switch, CAN extended IDs and CAN listen-only RX were added (test_final).

### 9.2 Architecture extension: wide lane + line receiver (2026-11-13, later)
Requested: I2C target, SPI dual/quad, I2S, USB RX, Ethernet RX. These need hardware, so two blocks were added:
`lanex.v` (8 pins, 32 x 48-bit steps, 1/2/4-bit multi-pin shifter, CONST register, START/STOP event flags) and
`linerx.v` (edge-resynchronising clock recovery + NRZI/Manchester decode + byte FIFO). All five protocols pass
independent-model tests at RTL and gate level; both blocks are mutation-tested. Cost: chip area rose from 0.497 to
0.683 mm2 (68% of 8x4 before P&R, 37.7K cells). Levers if P&R fails: drop one 4-pin lane (-66K um2), trim SERV RAM
(128 B -> 64 B), drop table readback on the wide lane (-~20K um2), reduce its table to 24 steps.

### 9.3 Generalisation pass (2026-11-26): primitives, not protocol modes
Feedback: do not inject one protocol into the architecture; take what a protocol teaches and add a *generic* primitive.
Done: general CRC engine (replaces the fixed reflected table), two programmable edge detectors (replace START/STOP flags),
parameterised line receiver (replaces the USB/Manchester modes), generic timer-capture step (from the autobaud probe),
and a hold-out protocol set (docs/holdout.md). All RTL comments now describe functions, not protocols. Mutation:
wide lane 32/32, line receiver 15/15. Jane Street's page (re-read): flexibility is the main criterion, and "the more
line coding, CRC and clock recovery the chip does itself, the better" - satisfied by making those functions programmable.
