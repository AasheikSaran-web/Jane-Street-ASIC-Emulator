SIM ?= icarus
TOPLEVEL_LANG = verilog
LANE_V ?= $(CURDIR)/../../src/lane.v
VERILOG_SOURCES = $(CURDIR)/tb_lane.v $(LANE_V)
TOPLEVEL = tb_lane
COCOTB_TEST_MODULES = test_lane_random
export PYTHONPATH := $(CURDIR)/../../tools:$(CURDIR)
include $(shell cocotb-config --makefiles)/Makefile.sim
