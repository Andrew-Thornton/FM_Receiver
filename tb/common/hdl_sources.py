"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : Python 3
-------------------------------------------------------------------------------
-- Description
--   The VHDL sources every FM_Receiver testbench builds, in dependency
--   order, and the repo paths they live under. No cocotb import, so scripts
--   that call NVC directly can use it too.
-------------------------------------------------------------------------------
"""

from pathlib import Path

REPO_ROOT  = Path(__file__).resolve().parents[2]       # tb/common -> repo root
SRC_DIR    = REPO_ROOT / "src"
COMMON_SRC = REPO_ROOT / "sub" / "VHDL_Common" / "src"
PY_SIM_DIR = REPO_ROOT / "py_sim"

# compiled into library vhdl_common
VHDL_COMMON_SOURCES = [
    COMMON_SRC / "common_pkg" / "common_types_pkg.vhd",
    COMMON_SRC / "dsp" / "math_utils_pkg.vhd",
    COMMON_SRC / "dsp" / "fir_filter_pkg.vhd",
    COMMON_SRC / "dsp" / "polyphase_decimator_symmetrical.vhd",
    COMMON_SRC / "dsp" / "complex_mult.vhd",
    COMMON_SRC / "dsp" / "atan2_cordic.vhd",
]

# compiled into the work library
FM_SOURCES = [
    SRC_DIR / "fm_demod_pkg.vhd",
    SRC_DIR / "fm_discriminator.vhd",
    SRC_DIR / "pilot_pll.vhd",
    SRC_DIR / "stereo_mixer.vhd",
    SRC_DIR / "deemphasis_filter.vhd",
    SRC_DIR / "fir_decimator.vhd",
    SRC_DIR / "stereo_matrix.vhd",
    SRC_DIR / "fm_demodulate.vhd",
    SRC_DIR / "i2s_transmitter.vhd",
    SRC_DIR / "fm_receiver.vhd",
]
