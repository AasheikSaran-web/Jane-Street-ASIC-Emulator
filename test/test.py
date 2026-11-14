# SPDX-License-Identifier: Apache-2.0
"""Tiny Tapeout flow test entry (RTL and gate-level).  Runs a fast, protocol-
complete subset; the full suite lives in test/sys, test/lane (see
scripts/run_all_tests.sh)."""
from test_smoke import host_interface_and_crossbar            # noqa: F401
from test_uart import uart_tx_formats, uart_rx_formats_and_tolerance   # noqa: F401
from test_spi import spi_all_modes_and_speeds                 # noqa: F401
from test_i2c import (i2c_write_read_repeated_start_stop,     # noqa: F401
                      i2c_clock_stretching, i2c_nack_paths_and_arbitration)
from test_concurrent import uart_spi_i2c_concurrently_with_crossbar_remap  # noqa: F401
