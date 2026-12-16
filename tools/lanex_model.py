"""Executable golden model of the wide lane (src/lanex.v); see docs/lanex_spec.md.
`LaneXModel.clock()` advances one clock from the state at the start of the clock."""

M8 = 0xFF
FIFO_DEPTH = 4

# word fields: (lo bit, width)
F_PIN_OUT, F_PIN_OE = (0, 8), (8, 8)
F_SHIFT, F_DIR, F_SAMP, F_HOLD, F_ILOAD, F_IDEC = (16, 1), (17, 1), (18, 1), (19, 1), (20, 1), (21, 1)
F_COND, F_ADDR, F_IMM = (22, 5), (27, 5), (32, 8)
F_TXSRC, F_PUSH, F_WIDTH, F_EVCLR = (40, 2), (42, 1), (43, 2), (45, 2)

C_NEVER, C_ALWAYS, C_ITER_NZ, C_ITER_Z = 0, 1, 2, 3
C_HI0, C_LO0 = 4, 12
C_TXF_NE, C_MISMATCH, C_EV0, C_EV1, C_NEV0, C_NEV1, C_HALT = 20, 21, 22, 23, 24, 25, 31
TX_NONE, TX_POP, TX_CONST, TX_ONES = 0, 1, 2, 3


def fld(w, f):
    lo, n = f
    return (w >> lo) & ((1 << n) - 1)


def wlen(w2):
    return 2 if w2 == 1 else 4 if w2 == 2 else 1


class LaneXModel:
    def __init__(self):
        self.mlo = [0] * 32
        self.mhi = [0] * 32
        self.reset()

    def reset(self):
        self.cq = (0, 0, 0, 0, 0)
        self.tick_div, self.pincfg = 1, 0
        self.idle_out = self.idle_oe = self.konst = 0
        self.running = self.done = 0
        self.pc, self.cw = 0, 0
        self.tick_cnt = self.hold_cnt = 0
        self.iter = 0
        self.tx_sh = self.rx_sh = 0
        self.last_bit = 0
        self.pout = self.poe = 0
        self.pin_m = self.pin_s = self.pin_sp = 0xFF
        self.fl_ev0 = self.fl_ev1 = 0
        self.ev0cfg = self.ev1cfg = 0
        self.tx_underrun = self.rx_overrun = self.tx_overflow = 0
        self.tmr = self.cap = 0
        self.txf, self.rxf = [], []

    def status(self):
        s = self.running | self.done << 1
        s |= (len(self.txf) == FIFO_DEPTH) << 2 | (len(self.txf) == 0) << 3
        s |= (len(self.rxf) == FIFO_DEPTH) << 4 | (len(self.rxf) == 0) << 5
        s |= self.tx_underrun << 6 | self.rx_overrun << 7 | self.tx_overflow << 8
        s |= len(self.txf) << 9 | len(self.rxf) << 12 | self.pc << 16
        s |= self.fl_ev0 << 21 | self.fl_ev1 << 22
        return s

    def read(self, addr):
        a5, sel = addr & 0x1F, (addr >> 5) & 3
        if sel == 1:
            return self.mlo[a5]
        if sel == 2:
            return self.mhi[a5]
        if sel == 0:
            return {0: self.status(), 1: self.tick_div, 2: self.pincfg,
                    3: self.idle_oe << 8 | self.idle_out,
                    4: self.rxf[0] if self.rxf else 0, 5: self.konst,
                    6: self.cap, 7: self.tmr, 8: self.ev0cfg, 9: self.ev1cfg}.get(a5, 0)
        return 0

    def clock(self, we=0, re=0, addr=0, wdata=0, pin_in_raw=0):
        pin_in_raw &= M8
        sel, a5 = (addr >> 5) & 3, addr & 0x1F
        is_csr, is_lo, is_hi = sel == 0, sel == 1, sel == 2
        w_ctrl = we and is_csr and a5 == 0
        w_div, w_cfg = we and is_csr and a5 == 1, we and is_csr and a5 == 2
        w_idle, w_tx = we and is_csr and a5 == 3, we and is_csr and a5 == 4
        w_const = we and is_csr and a5 == 5
        r_rx = re and is_csr and a5 == 4
        c_start = w_ctrl and wdata & 1
        c_abort = w_ctrl and (wdata >> 1) & 1
        c_flush = w_ctrl and (wdata >> 2) & 1
        c_clear = w_ctrl and (wdata >> 3) & 1
        c_idle = w_ctrl and (wdata >> 4) & 1
        raw = tuple(int(bool(x)) for x in (c_start, c_abort, c_flush, c_clear, c_idle))
        c_start, c_abort, c_flush, c_clear, c_idle = self.cq
        self.cq = raw
        data_base, sample_base, od_data = self.pincfg & 7, (self.pincfg >> 3) & 7, (self.pincfg >> 6) & 1

        cw = self.cw
        x_shift, x_dir, x_samp = fld(cw, F_SHIFT), fld(cw, F_DIR), fld(cw, F_SAMP)
        x_cond, x_addr, x_push = fld(cw, F_COND), fld(cw, F_ADDR), fld(cw, F_PUSH)
        x_wl = wlen(fld(cw, F_WIDTH))
        step_end = self.running and self.tick_cnt == 0 and self.hold_cnt == 0
        ps = self.pin_s

        if x_cond == C_ALWAYS:
            ct = 1
        elif x_cond == C_ITER_NZ:
            ct = int(self.iter != 0)
        elif x_cond == C_ITER_Z:
            ct = int(self.iter == 0)
        elif 4 <= x_cond <= 11:
            ct = (ps >> (x_cond - 4)) & 1
        elif 12 <= x_cond <= 19:
            ct = 1 - ((ps >> (x_cond - 12)) & 1)
        elif x_cond == C_TXF_NE:
            ct = int(len(self.txf) != 0)
        elif x_cond == C_MISMATCH:
            ct = int(((ps >> sample_base) & 1) != self.last_bit)
        elif x_cond == C_EV0:
            ct = self.fl_ev0
        elif x_cond == C_EV1:
            ct = self.fl_ev1
        elif x_cond == C_NEV0:
            ct = 1 - self.fl_ev0
        elif x_cond == C_NEV1:
            ct = 1 - self.fl_ev1
        else:
            ct = 0
        halt_now = step_end and x_cond == C_HALT
        nxt_pc = x_addr if ct else (self.pc + 1) & 31
        start_now = c_start and not self.running and not c_abort
        enter = start_now or (step_end and not halt_now and not c_abort)
        enter_pc = 0 if start_now else nxt_pc
        ew = self.mhi[enter_pc] << 32 | self.mlo[enter_pc]
        take_ev0 = step_end and x_cond == C_EV0 and self.fl_ev0
        take_ev1 = step_end and x_cond == C_EV1 and self.fl_ev1

        # exit
        gs = 0
        for k in range(x_wl):
            gs |= ((ps >> ((sample_base + k) & 7)) & 1) << k
        do_rx = step_end and x_samp
        rx_n = self.rx_sh
        if do_rx:
            rx_n = (((self.rx_sh << x_wl) & M8) | gs) if x_dir else \
                   ((self.rx_sh >> x_wl) | ((gs << (8 - x_wl)) & M8))
        rx_push_ok = step_end and x_push and len(self.rxf) != FIFO_DEPTH
        rx_push_ovf = step_end and x_push and len(self.rxf) == FIFO_DEPTH

        # entry
        e_txs, e_shift, e_dir = fld(ew, F_TXSRC), fld(ew, F_SHIFT), fld(ew, F_DIR)
        e_iload, e_idec, e_imm = fld(ew, F_ILOAD), fld(ew, F_IDEC), fld(ew, F_IMM)
        e_hold, e_wl = fld(ew, F_HOLD), wlen(fld(ew, F_WIDTH))
        pop_ok = enter and e_txs == TX_POP and len(self.txf) != 0
        pop_und = enter and e_txs == TX_POP and len(self.txf) == 0
        tx_a = self.tx_sh
        if enter:
            if e_txs == TX_POP:
                tx_a = 0xFF if not self.txf else self.txf[0]
            elif e_txs == TX_CONST:
                tx_a = self.konst
            elif e_txs == TX_ONES:
                tx_a = 0xFF
        if e_dir:
            g = (tx_a >> (8 - e_wl)) & ((1 << e_wl) - 1)
            tx_n = (tx_a << e_wl) & M8
        else:
            g = tx_a & ((1 << e_wl) - 1)
            tx_n = tx_a >> e_wl
        if not e_shift:
            tx_n = tx_a
        o_w, oe_w = fld(ew, F_PIN_OUT), fld(ew, F_PIN_OE)
        keep = o_w & ~oe_w & M8
        o_n = (o_w & ~keep) | (self.pout & keep)
        oe_n = (oe_w & ~keep) | (self.poe & keep)
        if e_shift:
            if e_wl == 1:
                if od_data:
                    o_n &= ~(1 << data_base)
                    en = ((oe_w >> data_base) & 1) & (1 - (g & 1))
                    oe_n = (oe_n & ~(1 << data_base)) | (en << data_base)
                else:
                    o_n = (o_n & ~(1 << data_base)) | ((g & 1) << data_base)
            else:
                for j in range(e_wl):
                    p = (data_base + j) & 7
                    o_n = (o_n & ~(1 << p)) | (((g >> j) & 1) << p)
        div_m1 = max(self.tick_div - 1, 0)
        imm_m1 = max(e_imm - 1, 0)

        # ----------------- next state
        n = dict(pin_m=pin_in_raw, pin_s=self.pin_m, pin_sp=self.pin_s)
        cap_ev = enter and fld(ew, (47, 1))
        n["tmr"] = 0 if cap_ev else min(self.tmr + 1, 0xFFFF)
        n["cap"] = self.tmr if cap_ev else self.cap
        c_st = take_ev0 or (enter and fld(ew, (45, 1)))
        c_sp = take_ev1 or (enter and fld(ew, (46, 1)))

        def detect(cfg):
            pa, et = cfg & 7, (cfg >> 3) & 3
            a, p = (ps >> pa) & 1, (self.pin_sp >> pa) & 1
            e = {0: 0, 1: int(not p and a), 2: int(p and not a), 3: p ^ a}[et]
            q = (not (cfg >> 5) & 1) or (((ps >> ((cfg >> 6) & 7)) & 1) == ((cfg >> 9) & 1))
            return int(bool(e and q))
        n["fl_ev0"] = int((self.fl_ev0 and not c_st) or detect(self.ev0cfg))
        n["fl_ev1"] = int((self.fl_ev1 and not c_sp) or detect(self.ev1cfg))
        n["ev0cfg"] = wdata & 0x3FF if (we and is_csr and a5 == 8) else self.ev0cfg
        n["ev1cfg"] = wdata & 0x3FF if (we and is_csr and a5 == 9) else self.ev1cfg
        n["tick_div"] = wdata & 0xFFFF if w_div else self.tick_div
        n["pincfg"] = wdata & 0xFFFF if w_cfg else self.pincfg
        n["idle_out"], n["idle_oe"] = (wdata & M8, (wdata >> 8) & M8) if w_idle else (self.idle_out, self.idle_oe)
        n["konst"] = wdata & M8 if w_const else self.konst
        n["running"], n["done"], n["pc"], n["cw"] = self.running, self.done, self.pc, self.cw
        n["tick_cnt"], n["hold_cnt"], n["iter"] = self.tick_cnt, self.hold_cnt, self.iter
        n["tx_sh"], n["rx_sh"], n["last_bit"] = self.tx_sh, self.rx_sh, self.last_bit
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
                n["pc"], n["cw"] = enter_pc, ew
                n["tx_sh"] = tx_n
                n["iter"] = (e_imm & 31) if e_iload else ((self.iter - 1) & 31 if e_idec else self.iter)
                if e_shift:
                    n["last_bit"] = g & 1
                n["pout"], n["poe"] = o_n, oe_n
                n["hold_cnt"] = imm_m1 if e_hold else 0
                n["tick_cnt"] = div_m1 if e_hold else 0

        txf, rxf = list(self.txf), list(self.rxf)
        tu, ro, to = self.tx_underrun, self.rx_overrun, self.tx_overflow
        if c_flush:
            txf, rxf = [], []
        else:
            if pop_ok:
                txf.pop(0)
            if w_tx and len(self.txf) != FIFO_DEPTH:
                txf.append(wdata & M8)
            if rx_push_ok:
                rxf.append(rx_n)
            if r_rx and len(self.rxf) != 0:
                rxf.pop(0)
        if c_clear:
            tu = ro = to = 0
        else:
            tu = 1 if pop_und else tu
            ro = 1 if rx_push_ovf else ro
            to = 1 if (w_tx and len(self.txf) == FIFO_DEPTH) else to
        for k, v in n.items():
            setattr(self, k, v)
        self.txf, self.rxf = txf, rxf
        self.tx_underrun, self.rx_overrun, self.tx_overflow = tu, ro, to
        if we and is_lo:
            self.mlo[a5] = wdata & 0xFFFFFFFF
        if we and is_hi:
            self.mhi[a5] = wdata & 0xFFFF
        return self.pout, self.poe
