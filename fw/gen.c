/* On-chip protocol generator (runs on SERV, RV32I, no multiply/divide).
 *
 * The host writes a short DESCRIPTOR into the mailbox (words 1..6) and then
 * the command word 0.  This firmware expands it into the lane's 16-step
 * microcode table + CSRs and starts nothing: the host then pushes data and
 * issues START.  tools/programs.py is the Python reference of every program
 * generated here; test/sys/test_serv_gen.py checks them word for word.
 *
 * mailbox (bus words 0xC8..0xCF):
 *   [0] cmd | lane<<8   (host writes LAST; firmware clears it when done)
 *   [1..6] parameters   [7] status: 1 = done, 0xE = unknown command
 */
#define BUS ((volatile unsigned *)0x40000000u)
#define MB  (BUS + 0xC8)

/* step word building blocks */
#define H(i) ((1u << (i)) | (1u << ((i) + 4)))   /* drive high */
#define L(i) (1u << ((i) + 4))                   /* drive low  */
#define K(i) (1u << (i))                         /* keep       */
#define SHIFT (1u << 8)
#define MSB   (1u << 9)
#define SAMP  (1u << 10)
#define HOLD  (1u << 11)
#define ILOAD (1u << 12)
#define IDEC  (1u << 13)
#define PS    (ILOAD | IDEC)
#define POP   (1u << 30)
#define PUSH  (1u << 31)
#define C(c)  ((unsigned)(c) << 14)
#define A(a)  ((unsigned)(a) << 18)
#define I(n)  ((unsigned)(n) << 22)
#define NEVER 0
#define ALWAYS 1
#define ITER_NZ 2
#define HI(n) (4 + (n))
#define LO(n) (8 + (n))
#define TXF_NE 12
#define MISMATCH 13
#define PAR 14
#define HALT 15

static unsigned base;
static void csr(unsigned reg, unsigned v) { BUS[base + reg] = v; }
static void st(unsigned i, unsigned w)   { BUS[base + 0x10 + i] = w; }
static void cfg(unsigned div, unsigned pincfg, unsigned idle) {
    csr(1, div); csr(2, pincfg); csr(3, idle);
}

static void uart_tx(unsigned div, unsigned nb, unsigned par, unsigned stop) {
    cfg(div, par == 2 ? (1u << 7) : 0, 0x11);
    unsigned n = 0;
    st(n++, H(0) | POP | ILOAD | I(nb));
    st(n++, L(0) | HOLD | I(1));
    st(n++, L(0) | SHIFT | HOLD | IDEC | C(ITER_NZ) | A(2) | I(1));
    if (par) st(n++, L(0) | PS | HOLD | I(1));
    st(n, H(0) | HOLD | C(TXF_NE) | A(0) | I(stop)); n++;
    st(n, H(0) | C(HALT));
}

static void uart_rx(unsigned hd, unsigned nb, unsigned par, unsigned cont) {
    cfg(hd, (par == 2 ? (1u << 7) : 0) | (0u << 2), 0);
    unsigned n = 0, perr, stop, ferr;
    st(n++, ILOAD | C(HI(0)) | A(0) | I(nb));
    st(n++, HOLD | C(HI(0)) | A(0) | I(1));
    st(n++, HOLD | SAMP | IDEC | C(ITER_NZ) | A(2) | I(2));
    if (par == 0) {
        stop = n; ferr = n + 2;
        st(n++, HOLD | C(LO(0)) | A(ferr) | I(2));
        st(n++, PUSH | (cont ? (C(ALWAYS) | A(0)) : C(HALT)));
        st(n++, C(HALT));
    } else if (par == 1) {                     /* even */
        perr = n + 5; ferr = n + 4;
        st(n++, HOLD | SAMP | PS | I(2));
        st(n++, C(PAR) | A(perr));
        st(n++, HOLD | C(LO(0)) | A(ferr) | I(2));
        st(n++, PUSH | (cont ? (C(ALWAYS) | A(0)) : C(HALT)));
        st(n++, C(HALT));
        st(n++, C(HALT));
    } else {                                   /* odd */
        stop = n + 3; ferr = n + 5;
        st(n++, HOLD | SAMP | PS | I(2));
        st(n++, C(PAR) | A(stop));
        st(n++, C(HALT));                      /* perr */
        st(n++, HOLD | C(LO(0)) | A(ferr) | I(2));
        st(n++, PUSH | (cont ? (C(ALWAYS) | A(0)) : C(HALT)));
        st(n++, C(HALT));
    }
    (void)stop; (void)perr;
}

static void spi(unsigned mode, unsigned hd) {
    unsigned cpol = (mode >> 1) & 1, cpha = mode & 1;
    unsigned al = (cpol ^ cpha), bl = 1 - al;
    unsigned idle = cpol ? H(0) : L(0);
    unsigned a = al ? H(0) : L(0), b = bl ? H(0) : L(0);
    cfg(hd, (1u) | (2u << 2), (0x8u | cpol) | (0xBu << 4));
    unsigned cs = L(3), csh = H(3);
    st(0, idle | K(1) | cs | POP | ILOAD | I(8));
    st(1, a | K(1) | cs | SHIFT | SAMP | MSB | HOLD | I(1));
    st(2, b | K(1) | cs | HOLD | IDEC | C(ITER_NZ) | A(1) | I(1));
    st(3, idle | K(1) | cs | PUSH | HOLD | C(TXF_NE) | A(0) | I(1));
    st(4, idle | K(1) | csh | HOLD | I(1));
    st(5, idle | K(1) | csh | C(HALT));
}

static void i2c_cfg(unsigned div) { cfg(div, 0x100, 0); }

static void i2c_start(unsigned div, unsigned rep) {
    i2c_cfg(div);
    if (rep) {
        st(0, L(1) | HOLD | I(1));
        st(1, C(LO(1)) | A(1));
        st(2, K(0) | K(1) | HOLD | I(1));
        st(3, L(0) | K(1) | HOLD | I(1));
        st(4, K(0) | L(1) | HOLD | I(1));
        st(5, K(0) | K(1) | C(HALT));
    } else {
        st(0, L(0) | K(1) | HOLD | I(1));
        st(1, K(0) | L(1) | HOLD | I(1));
        st(2, K(0) | K(1) | C(HALT));
    }
}

static void i2c_write(unsigned div) {
    i2c_cfg(div);
    st(0, K(0) | L(1) | POP | ILOAD | I(8));
    st(1, H(0) | L(1) | SHIFT | MSB | HOLD | I(1));
    st(2, K(0) | C(LO(1)) | A(2));
    st(3, K(0) | K(1) | HOLD | C(MISMATCH) | A(11) | I(2));
    st(4, K(0) | L(1) | HOLD | IDEC | C(ITER_NZ) | A(1) | I(1));
    st(5, L(1) | HOLD | I(2));
    st(6, K(0) | C(LO(1)) | A(6));
    st(7, K(0) | K(1) | HOLD | C(HI(0)) | A(10) | I(2));
    st(8, K(0) | L(1) | HOLD | C(TXF_NE) | A(0) | I(1));
    st(9, L(1) | C(HALT));
    st(10, K(0) | K(1) | C(HALT));
    st(11, C(HALT));
}

static void i2c_read(unsigned div) {
    i2c_cfg(div);
    st(0, L(1) | POP | ILOAD | I(8));
    st(1, C(LO(1)) | A(1));
    st(2, K(0) | K(1) | HOLD | SAMP | MSB | I(2));
    st(3, K(0) | L(1) | HOLD | IDEC | C(ITER_NZ) | A(1) | I(2));
    st(4, K(0) | L(1) | PUSH | C(TXF_NE) | A(6));
    st(5, L(1) | HOLD | C(ALWAYS) | A(7) | I(2));
    st(6, L(0) | L(1) | HOLD | I(2));
    st(7, K(0) | C(LO(1)) | A(7));
    st(8, K(0) | K(1) | HOLD | I(2));
    st(9, K(0) | L(1) | HOLD | C(TXF_NE) | A(0) | I(1));
    st(10, L(1) | C(HALT));
}

static void i2c_stop(unsigned div) {
    i2c_cfg(div);
    st(0, L(0) | L(1) | HOLD | I(1));
    st(1, K(0) | C(LO(1)) | A(1));
    st(2, K(0) | K(1) | HOLD | I(1));
    st(3, K(1) | HOLD | I(2));
    st(4, C(HALT));
}

static void stream(unsigned n, unsigned usb) {
    /* zero-overhead line streamer; mirrors tools/programs.py::_line_stream */
    unsigned pins = usb ? (H(0) | H(1)) : H(0);
    unsigned rest = usb ? 6 : 5, k = 0;
    cfg(1, usb ? 0x50 : 0, usb ? 0x32 : 0x11);
    st(k, pins | POP | SHIFT | ILOAD | C(TXF_NE) | A(rest) | I(7)); k++;
    st(k, K(0) | K(1) | HOLD | I(n - 1)); k++;
    st(k, pins | SHIFT | HOLD | IDEC | C(ITER_NZ) | A(2) | I(n)); k++;
    if (usb) {
        st(k, L(0) | L(1) | HOLD | I(n + n)); k++;
        st(k, L(0) | H(1) | HOLD | I(n)); k++;
        st(k, L(0) | H(1) | C(HALT)); k++;
    } else {
        st(k, H(0) | HOLD | I(n << 2)); k++;
        st(k, H(0) | C(HALT)); k++;
    }
    st(k, K(0) | K(1) | HOLD | I(n - 1)); k++;                                  /* rest   */
    st(k, pins | SHIFT | HOLD | IDEC | C(ITER_NZ) | A(rest + 1) | I(n)); k++;   /* loop   */
    st(k, pins | POP | SHIFT | ILOAD | C(TXF_NE) | A(rest) | I(7)); k++;        /* first2 */
    st(k, K(0) | K(1) | HOLD | C(ALWAYS) | A(2) | I(n - 1));                    /* lrest2 */
}

static void noc(void) {
    cfg(1, 1, 0x30);
    st(0, L(0) | K(1) | POP | ILOAD | I(8));
    st(1, L(0) | H(1) | SHIFT | HOLD | I(1));
    st(2, H(0) | K(1) | C(LO(2)) | A(2));
    st(3, L(0) | K(1) | C(HI(2)) | A(3));
    st(4, L(0) | K(1) | IDEC | C(ITER_NZ) | A(1));
    st(5, L(0) | K(1) | C(TXF_NE) | A(0));
    st(6, L(0) | K(1) | C(HALT));
}

static void ps2(unsigned tick) {
    cfg(tick, (1u << 7) | (1u << 8), 0);
    st(0, POP | ILOAD | I(8));
    st(1, L(0) | HOLD | I(1));
    st(2, K(0) | L(1) | HOLD | I(2));
    st(3, K(0) | HOLD | I(1));
    st(4, H(0) | SHIFT | HOLD | IDEC | I(1));
    st(5, K(0) | L(1) | HOLD | I(2));
    st(6, K(0) | HOLD | C(ITER_NZ) | A(4) | I(1));
    st(7, H(0) | PS | HOLD | I(1));
    st(8, K(0) | L(1) | HOLD | I(2));
    st(9, K(0) | HOLD | I(1));
    st(10, HOLD | I(1));
    st(11, K(0) | L(1) | HOLD | I(2));
    st(12, K(0) | HOLD | C(TXF_NE) | A(0) | I(1));
    st(13, C(HALT));
}

int main(void) {
    for (;;) {
        unsigned c = MB[0];
        if (!c) continue;
        unsigned cmd = c & 0xFF, lane = (c >> 8) & 3;
        unsigned p1 = MB[1], p2 = MB[2], p3 = MB[3], p4 = MB[4];
        base = lane ? (lane == 1 ? 0x40 : 0x80) : 0x00;
        unsigned ok = 1;
        switch (cmd) {
        case 1:  uart_tx(p1, p2, p3, p4); break;
        case 2:  uart_rx(p1, p2, p3, p4); break;
        case 3:  spi(p1, p2); break;
        case 4:  i2c_start(p1, 0); break;
        case 5:  i2c_start(p1, 1); break;
        case 6:  i2c_write(p1); break;
        case 7:  i2c_read(p1); break;
        case 8:  i2c_stop(p1); break;
        case 9:  stream(p1, 1); break;     /* USB low-speed */
        case 10: stream(p1, 0); break;     /* Manchester */
        case 11: ps2(p1); break;
        case 12: noc(); break;
        default: ok = 0;
        }
        MB[7] = ok ? 1 : 0xE;
        MB[0] = 0;
    }
}
