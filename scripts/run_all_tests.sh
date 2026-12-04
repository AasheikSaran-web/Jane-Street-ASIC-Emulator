#!/usr/bin/env bash
# Full regression: lane RTL vs golden model (random), mutation testing,
# chip-level protocol tests (UART/SPI/I2C/USB-LS/10BASE-T/PS2/NoC/CRC), area.
set -e
cd "$(dirname "$0")/.."
source .venv/bin/activate
echo "== 1/4 lane RTL vs golden model (random microcode) =="
make -C test/lane
echo "== 2/4 chip-level protocol tests =="
for m in test_smoke test_uart test_spi test_i2c test_extra test_concurrent test_serv_gen test_more test_can test_can_ref test_can_rx test_stuff_generic test_swd test_final test_linerx test_wide test_holdout test_crc \
         test_tp_uart test_tp_spi test_tp_i2c test_tp_jtag test_tp_usb test_tp_crc test_tp_eth test_tp_sigrok; do
  make -C test/sys COCOTB_TEST_MODULES=$m
done
echo "== 3/4 TT-flow test entry (test/test.py) =="
make -C test -B
echo "== 4/4 mutation testing of lane.v (slow) =="
python tools/mutate_lane.py
echo "== (re)generate firmware ROM check =="
python tools/gen_rom.py && git diff --stat src/serv_rom.v || true
echo "== area (generic IHP mapping, needs /tmp/ihp/stdcell_typ.lib) =="
[ -f /tmp/ihp/stdcell_typ.lib ] && yosys -s scripts/synth_area.ys >/dev/null && grep -i "chip area" /tmp/synth_stat.txt || true
