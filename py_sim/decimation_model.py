"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : Python 3
-------------------------------------------------------------------------------
-- Description
--   Bit-exact model of the fm_receiver decimation chain (src/fm_receiver.vhd).
--
--   Ten decimate-by-2 stages take 245.76 MSPS down to 240 kSPS:
--       stages 0-7 : FIR3   (245.76 MHz -> 960 kHz)
--       stage  8   : FIR2   (960 kHz   -> 480 kHz)
--       stage  9   : FIR1A  (480 kHz   -> 240 kHz)
--
--   Each stage matches polyphase_decimator_symmetrical.vhd from VHDL_Common,
--   which gives the same outputs as polyphase_decimator.vhd:
--       y[m] = floor( (h * x)[2m+1] / 2**GAIN_BITS )
--   with x[n] = 0 before the first input, so output m follows the odd input
--   2m+1, and the arithmetic shift right gives unity DC gain. I and Q are
--   filtered by identical, independent chains.
--
--   The RTL keeps 16 bits between stages and would wrap on overflow, so the
--   model raises OverflowError instead of returning values the RTL cannot
--   produce.
--
--   Coefficients are parsed from VHDL_Common's fir_filter_pkg.vhd, so the
--   VHDL package is the only copy of them.
-------------------------------------------------------------------------------
"""

import re
from pathlib import Path

import numpy as np

FIR_FILTER_PKG = (Path(__file__).resolve().parents[1]
                  / "sub" / "VHDL_Common" / "src" / "dsp" / "fir_filter_pkg.vhd")

INPUT_RATE_HZ  = 245_760_000
NUM_STAGES     = 10
DECIMATION     = 2 ** NUM_STAGES                  # 1024
OUTPUT_RATE_HZ = INPUT_RATE_HZ // DECIMATION      # 240 kHz
DATA_WIDTH     = 16                               # bits of I and Q between stages

# Half-band used by each stage, first stage first
STAGE_FILTERS = ["FIR3"] * (NUM_STAGES - 2) + ["FIR2", "FIR1A"]


def read_coefficient_set(name):
    """Return (coefficients as int64, GAIN_BITS) for RFSOC_<name> in fir_filter_pkg.vhd."""
    if not FIR_FILTER_PKG.exists():
        raise FileNotFoundError(
            f"{FIR_FILTER_PKG} not found, run `git submodule update --init --recursive`")
    text = FIR_FILTER_PKG.read_text()

    match = re.search(rf"constant\s+RFSOC_{name}_COEF\s*:[^;]*?:=(.*?);", text, re.S)
    if match is None:
        raise ValueError(f"RFSOC_{name}_COEF not found in {FIR_FILTER_PKG.name}")
    coefficients = [int(v) for v in re.findall(r"to_signed\(\s*(-?\d+)\s*,", match.group(1))]

    match = re.search(rf"constant\s+RFSOC_{name}_GAIN_BITS\s*:\s*natural\s*:=\s*(\d+)\s*;", text)
    if match is None:
        raise ValueError(f"RFSOC_{name}_GAIN_BITS not found in {FIR_FILTER_PKG.name}")
    return np.array(coefficients, dtype=np.int64), int(match.group(1))


COEFFICIENT_SETS = {name: read_coefficient_set(name) for name in set(STAGE_FILTERS)}


def decimate_by_2(x, coefficients, gain_bits):
    """
    One decimator stage: full-rate FIR, keep the output after each
    odd input, then the RTL's arithmetic (floor) shift right.
    """
    full_rate = np.convolve(x, coefficients)[: len(x)]
    return full_rate[1::2] >> gain_bits


def decimate_chain(x):
    """
    Decimate one component (I or Q) from 245.76 MSPS to 240 kSPS.

    x is a sequence of integers that fit DATA_WIDTH bits. Returns int64
    outputs, len(x) // 1024 of them, exactly as the RTL produces them.
    """
    limit = 2 ** (DATA_WIDTH - 1)
    y = np.asarray(x, dtype=np.int64)
    if len(y) and (y.min() < -limit or y.max() >= limit):
        raise OverflowError(f"input does not fit {DATA_WIDTH} bits")

    for stage, name in enumerate(STAGE_FILTERS):
        coefficients, gain_bits = COEFFICIENT_SETS[name]
        y = decimate_by_2(y, coefficients, gain_bits)
        if len(y) and (y.min() < -limit or y.max() >= limit):
            raise OverflowError(
                f"stage {stage} ({name}) output exceeds {DATA_WIDTH} bits, the RTL would wrap")
    return y


def decimate_iq(real, imag):
    """Decimate I and Q, returning (real_out, imag_out) at 240 kSPS."""
    return decimate_chain(real), decimate_chain(imag)
