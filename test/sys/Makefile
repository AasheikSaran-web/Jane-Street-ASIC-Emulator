SIM ?= icarus
TOPLEVEL_LANG = verilog
SRC = $(CURDIR)/../../src
LINERX_V ?= $(SRC)/linerx.v
SERV_V = serv_aligner.v serv_alu.v serv_bufreg.v serv_bufreg2.v serv_compdec.v serv_csr.v serv_ctrl.v serv_decode.v serv_immdec.v serv_mem_if.v serv_rf_if.v serv_rf_ram.v serv_rf_ram_if.v serv_rf_top.v serv_state.v serv_top.v serv_rom.v serv_host.v
VERILOG_SOURCES = $(CURDIR)/tb_chip.v $(SRC)/clkgate.v $(SRC)/lane.v $(SRC)/host_if.v $(SRC)/crc_engine.v $(LINERX_V) $(SRC)/lanex.v $(addprefix $(SRC)/,$(SERV_V)) $(SRC)/project.v
TOPLEVEL = tb_chip
COCOTB_TEST_MODULES ?= test_basic
export PYTHONPATH := $(CURDIR)/../../tools:$(CURDIR)$(if $(TP_SITE),:$(TP_SITE))
include $(shell cocotb-config --makefiles)/Makefile.sim
