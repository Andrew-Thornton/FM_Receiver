# Makefile

# defaults
SIM ?= nvc
TOPLEVEL_LANG ?= vhdl

VHDL_LIB_ORDER = vhdl_common

VHDL_SOURCES_vhdl_common += $(PWD)/../../sub/VHDL_Common/src/common_pkg/common_types_pkg.vhd
VHDL_SOURCES_vhdl_common += $(PWD)/../../sub/VHDL_Common/src/dsp/math_utils_pkg.vhd
VHDL_SOURCES_vhdl_common += $(PWD)/../../sub/VHDL_Common/src/dsp/fir_filter_pkg.vhd
VHDL_SOURCES_vhdl_common += $(PWD)/../../sub/VHDL_Common/src/dsp/polyphase_decimator_symmetrical.vhd
VHDL_SOURCES_vhdl_common += $(PWD)/../../sub/VHDL_Common/src/dsp/complex_mult.vhd
VHDL_SOURCES_vhdl_common += $(PWD)/../../sub/VHDL_Common/src/dsp/atan2_cordic.vhd
VHDL_SOURCES += $(PWD)/../../src/fm_demodulate.vhd
VHDL_SOURCES += $(PWD)/../../src/fm_receiver.vhd

COCOTB_TOPLEVEL = fm_receiver

COCOTB_TEST_MODULES = fm_receiver_tb

SIM_ARGS += --wave=wave.vcd
SIM_ARGS += --dump-arrays

include $(shell cocotb-config --makefiles)/Makefile.sim
