"""Executable golden model of one protocol lane (see docs/lane_spec.md).

`LaneModel.clock(...)` advances exactly one clock using only the state at the
start of the clock (register-transfer semantics), so it can be compared
cycle-for-cycle against the RTL for ANY microcode table.  Because the model
interprets the loaded table itself, verification of a new protocol needs no
new per-protocol reference model - only a new table.
"""

M8, M4, M16 = 0xFF, 0xF, 0xFFFF

# ---- microcode word field helpers (single source of truth for the tools) ----
F_PIN_OUT, F_PIN_OE = (0, 4), (4, 4)
F_SHIFT_EN, F_SHIFT_DIR, F_SAMPLE_EN = (8, 1), (9, 1), (10, 1)
F_HOLD_LOAD, F_ITER_LOAD, F_ITER_DEC = (11, 1), (12, 1), (13, 1)
F_COND, F_ADDR, F_IMM = (14, 4), (18, 4), (22, 8)
F_TX_POP, F_RX_PUSH = (30, 1), (31, 1)

COND_NEVER, COND_ALWAYS, COND_ITER_NZ, COND_ITER_Z = 0, 1, 2, 3
COND_PIN_HI = [4, 5, 6, 7]
COND_PIN_LO = [8, 9, 10, 11]
COND_TXF_NE, COND_MISMATCH, COND_PAR, COND_HALT = 12, 13, 14, 15

FIFO_DEPTH = 4


def fld(w, f):
    lo, n = f
    return (w >> lo) & ((1 << n) - 1)


class LaneModel:
    def __init__(self):
        self.reset()
        self.mem = [0] * 16

    def reset(self):
        self.cq = (0, 0, 0, 0, 0)
        self.tick_div = 1
        self.pincfg = 0
        self.idle_out = 0
        self.idle_oe = 0
        self.running = 0
        self.done = 0
        self.pc = 0
        self.tick_cnt = 0
        self.hold_cnt = 0
        self.iter = 0
        self.tx_sh = 0
        self.rx_sh = 0
        self.par = 0
        self.last_bit = 0
        self.pout = 0
        self.poe = 0
        self.pin_m = 0xF
        self.pin_s = 0xF
        self.tx_underrun = 0
        self.rx_overrun = 0
        self.tx_overflow = 0
        self.txf = []
        self.rxf = []
        if not hasattr(self, "mem"):
            self.mem = [0] * 16

    # -------------------------------------------------------------- reads
    def status(self):
        s = 0
        s |= self.running << 0
        s |= self.done << 1
        s |= (len(self.txf) == FIFO_DEPTH) << 2
        s |= (len(self.txf) == 0) << 3
        s |= (len(self.rxf) == FIFO_DEPTH) << 4
        s |= (len(self.rxf) == 0) << 5
        s |= self.tx_underrun << 6
        s |= self.rx_overrun << 7
        s |= self.tx_overflow << 8
        s |= len(self.txf) << 9
        s |= len(self.rxf) << 12
        s |= self.pc << 16
        return s

    def read(self, addr):
        if (addr >> 4) & 3 == 1:
            return self.mem[addr & 0xF]
        r = addr & 0xF
        if r == 0:
            return self.status()
        if r == 1:
            return self.tick_div
        if r == 2:
            return self.pincfg
        if r == 3:
            return (self.idle_oe << 4) | self.idle_out
        if r == 4:
            return self.rxf[0] if self.rxf else 0
        return 0

    # -------------------------------------------------------------- clock
    def clock(self, we=0, re=0, addr=0, wdata=0, pin_in_raw=0):
        """Advance one clock. Returns (pin_out, pin_oe) visible AFTER the edge."""
        pin_in_raw &= 0xF
        is_csr = ((addr >> 4) & 3) == 0
        is_imem = ((addr >> 4) & 3) == 1
        r = addr & 0xF
        w_ctrl = we and is_csr and r == 0
        w_div = we and is_csr and r == 1
        w_cfg = we and is_csr and r == 2
        w_idle = we and is_csr and r == 3
        w_tx = we and is_csr and r == 4
        r_rx = re and is_csr and r == 4
        c_start = w_ctrl and (wdata & 1)
        c_abort = w_ctrl and ((wdata >> 1) & 1)
        c_flush = w_ctrl and ((wdata >> 2) & 1)
        c_clear = w_ctrl and ((wdata >> 3) & 1)
        c_idle = w_ctrl and ((wdata >> 4) & 1)
        raw = tuple(int(bool(x)) for x in (c_start, c_abort, c_flush, c_clear, c_idle))
        c_start, c_abort, c_flush, c_clear, c_idle = self.cq
        self.cq = raw

        data_pin = self.pincfg & 3
        sample_pin = (self.pincfg >> 2) & 3
        comp_pin = (self.pincfg >> 4) & 3
        comp_en = (self.pincfg >> 6) & 1
        par_odd = (self.pincfg >> 7) & 1
        od_data = (self.pincfg >> 8) & 1

        cw = self.mem[self.pc]
        x_shift = fld(cw, F_SHIFT_EN)
        x_dir = fld(cw, F_SHIFT_DIR)
        x_samp = fld(cw, F_SAMPLE_EN)
        x_cond = fld(cw, F_COND)
        x_addr = fld(cw, F_ADDR)
        x_push = fld(cw, F_RX_PUSH)
        x_ps = fld(cw, F_ITER_LOAD) and fld(cw, F_ITER_DEC)

        step_end = self.running and self.tick_cnt == 0 and self.hold_cnt == 0
        pin_s = self.pin_s

        if x_cond == COND_NEVER:
            cond_true = 0
        elif x_cond == COND_ALWAYS:
            cond_true = 1
        elif x_cond == COND_ITER_NZ:
            cond_true = int(self.iter != 0)
        elif x_cond == COND_ITER_Z:
            cond_true = int(self.iter == 0)
        elif 4 <= x_cond <= 7:
            cond_true = (pin_s >> (x_cond & 3)) & 1
        elif 8 <= x_cond <= 11:
            cond_true = 1 - ((pin_s >> (x_cond & 3)) & 1)
        elif x_cond == COND_TXF_NE:
            cond_true = int(len(self.txf) != 0)
        elif x_cond == COND_MISMATCH:
            cond_true = int(((pin_s >> sample_pin) & 1) != self.last_bit)
        elif x_cond == COND_PAR:
            cond_true = self.par
        else:
            cond_true = 0

        halt_now = step_end and x_cond == COND_HALT
        nxt_pc = x_addr if cond_true else (self.pc + 1) & 0xF

        start_now = c_start and not self.running and not c_abort
        enter = start_now or (step_end and not halt_now and not c_abort)
        enter_pc = 0 if start_now else nxt_pc
        ew = self.mem[enter_pc]

        # exit-side
        samp_val = (pin_s >> sample_pin) & 1
        do_rx = step_end and x_samp and not x_ps
        if do_rx:
            rx_n = (((self.rx_sh << 1) & M8) | samp_val) if x_dir else \
                   ((self.rx_sh >> 1) | (samp_val << 7))
        else:
            rx_n = self.rx_sh
        par_exit = self.par ^ (1 if (step_end and x_samp and samp_val) else 0)
        rx_push_ok = step_end and x_push and len(self.rxf) != FIFO_DEPTH
        rx_push_ovf = step_end and x_push and len(self.rxf) == FIFO_DEPTH

        # entry-side
        e_pop = fld(ew, F_TX_POP)
        e_shift = fld(ew, F_SHIFT_EN)
        e_samp = fld(ew, F_SAMPLE_EN)
        e_dir = fld(ew, F_SHIFT_DIR)
        e_iload = fld(ew, F_ITER_LOAD)
        e_idec = fld(ew, F_ITER_DEC)
        e_imm = fld(ew, F_IMM)
        e_hold = fld(ew, F_HOLD_LOAD)

        pop_ok = enter and e_pop and len(self.txf) != 0
        pop_und = enter and e_pop and len(self.txf) == 0
        tx_pop_v = 0xFF if not self.txf else self.txf[0]
        tx_a = tx_pop_v if (enter and e_pop) else self.tx_sh
        e_ps = e_iload and e_idec
        e_sh = e_shift and not e_ps
        drive_data = e_shift or e_ps
        bit_out = (tx_a >> 7) & 1 if e_dir else tx_a & 1
        if e_sh:
            tx_n = ((tx_a << 1) & M8) if e_dir else (tx_a >> 1)
        else:
            tx_n = tx_a
        dbit = (par_exit ^ par_odd) if e_ps else bit_out

        o_w, oe_w = fld(ew, F_PIN_OUT), fld(ew, F_PIN_OE)
        keep = o_w & ~oe_w & 0xF          # OUT=1,OE=0 -> keep previous pin state
        o_n = (o_w & ~keep) | (self.pout & keep)
        oe_n = (oe_w & ~keep) | (self.poe & keep)
        if drive_data:
            if od_data:
                o_n &= ~(1 << data_pin)
                en = ((oe_w >> data_pin) & 1) & (1 - dbit)   # raw PIN_OE, not KEEP
                oe_n = (oe_n & ~(1 << data_pin)) | (en << data_pin)
            else:
                o_n = (o_n & ~(1 << data_pin)) | (dbit << data_pin)
        if e_sh and comp_en:
            o_n = (o_n & ~(1 << comp_pin)) | ((1 - dbit) << comp_pin)

        div_m1 = 0 if self.tick_div == 0 else self.tick_div - 1
        imm_m1 = 0 if e_imm == 0 else e_imm - 1

        # ---------------- compute next state (from old state only) --------
        n = {}
        n["pin_m"] = pin_in_raw
        n["pin_s"] = self.pin_m
        n["tick_div"] = wdata & M16 if w_div else self.tick_div
        n["pincfg"] = wdata & M16 if w_cfg else self.pincfg
        n["idle_out"], n["idle_oe"] = self.idle_out, self.idle_oe
        if w_idle:
            n["idle_out"], n["idle_oe"] = wdata & 0xF, (wdata >> 4) & 0xF
        n["running"], n["done"] = self.running, self.done
        n["pc"] = self.pc
        n["tick_cnt"], n["hold_cnt"] = self.tick_cnt, self.hold_cnt
        n["iter"], n["tx_sh"], n["rx_sh"] = self.iter, self.tx_sh, self.rx_sh
        n["par"], n["last_bit"] = self.par, self.last_bit
        n["pout"], n["poe"] = self.pout, self.poe

        if c_abort:
            n["running"], n["done"] = 0, 0
            n["pout"], n["poe"] = self.idle_out, self.idle_oe
        else:
            if c_idle and not self.running:
                n["pout"], n["poe"] = self.idle_out, self.idle_oe
            if c_clear:
                n["done"] = 0
            if self.running and not step_end:
                if self.tick_cnt != 0:
                    n["tick_cnt"] = self.tick_cnt - 1
                else:
                    n["hold_cnt"] = (self.hold_cnt - 1) & M8
                    n["tick_cnt"] = div_m1
            n["rx_sh"] = rx_n
            if halt_now:
                n["running"], n["done"] = 0, 1
            if enter:
                n["running"], n["done"] = 1, 0
                n["pc"] = enter_pc
                n["tx_sh"] = tx_n
                if e_ps:
                    n["par"] = par_exit
                else:
                    if e_iload:
                        n["iter"] = e_imm & 0xF
                    elif e_idec:
                        n["iter"] = (self.iter - 1) & 0xF
                    if e_iload:
                        n["par"] = 0
                    elif e_sh:
                        n["par"] = par_exit ^ bit_out
                    else:
                        n["par"] = par_exit
                if drive_data:
                    n["last_bit"] = dbit
                n["pout"], n["poe"] = o_n, oe_n
                n["hold_cnt"] = imm_m1 if e_hold else 0
                n["tick_cnt"] = div_m1 if e_hold else 0
            else:
                n["par"] = par_exit

        # FIFOs / flags
        txf, rxf = list(self.txf), list(self.rxf)
        n_tx_und, n_rx_ovr, n_tx_ovf = self.tx_underrun, self.rx_overrun, self.tx_overflow
        if c_flush:
            txf, rxf = [], []
        else:
            host_push_ok = w_tx and len(self.txf) != FIFO_DEPTH
            if pop_ok:
                txf.pop(0)
            if host_push_ok:
                txf.append(wdata & 0xFF)
            if rx_push_ok:
                rxf.append(rx_n)
            if r_rx and len(self.rxf) != 0:
                rxf.pop(0)
        if c_clear:
            n_tx_und = n_rx_ovr = n_tx_ovf = 0
        else:
            if pop_und:
                n_tx_und = 1
            if rx_push_ovf:
                n_rx_ovr = 1
            if w_tx and len(self.txf) == FIFO_DEPTH:
                n_tx_ovf = 1
        # NOTE: FIFO order: RTL pops head and pushes tail independently, so
        # the host-push + lane-pop on an exactly-full FIFO is dropped (full is
        # evaluated on the registered count).  Reproduced above.

        # commit
        imem_write = we and is_imem
        for k, v in n.items():
            setattr(self, k, v)
        self.txf, self.rxf = txf, rxf
        self.tx_underrun, self.rx_overrun, self.tx_overflow = n_tx_und, n_rx_ovr, n_tx_ovf
        if imem_write:
            self.mem[addr & 0xF] = wdata & 0xFFFFFFFF
        return self.pout, self.poe
