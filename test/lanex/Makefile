SIM ?= icarus
TOPLEVEL_LANG = verilog
LANEX_V ?= $(CURDIR)/../../src/lanex.v
VERILOG_SOURCES = $(CURDIR)/tb_lanex.v $(CURDIR)/../../src/clkgate.v $(LANEX_V)
TOPLEVEL = tb_lanex
COCOTB_TEST_MODULES = test_lanex_random
export PYTHONPATH := $(CURDIR)/../../tools:$(CURDIR)
include $(shell cocotb-config --makefiles)/Makefile.sim
