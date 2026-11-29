"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for stereo_matrix: L, R = (S +- D * DROOP_GAIN /
--   2**DROOP_BITS) >> OUTPUT_SHIFT, saturated.
--
--   Tests
--   -----
--   test_stream
--       Full-scale random S and D, which also saturate the outputs, and the
--       extremes, checked bit-exactly against
--       demodulation_model.stereo_matrix.
--   test_reset_mid_stream
--       A reset part way through, then a fresh stream.
-------------------------------------------------------------------------------
"""

import sys
from pathlib import Path

import numpy as np
import pytest
import cocotb

TB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TB_DIR.parent / "common"))
from stream_harness import Block, check_stream, check_reset_mid_stream, run_nvc  # noqa: E402
import demodulation_model as dm  # noqa: E402

SAMPLES = 5000
SPACING = 2


def stimulus(n, rng):
    lo, hi = -2 ** (dm.MPX_W - 1), 2 ** (dm.MPX_W - 1)
    s = rng.integers(lo, hi, n)
    d = rng.integers(lo, hi, n)
    extremes = [(lo, lo), (lo, hi - 1), (hi - 1, lo), (hi - 1, hi - 1), (0, 0)]
    for k, (a, b) in enumerate(extremes):
        s[k], d[k] = a, b
    return {"s_i": s, "d_i": d}


def model(stim):
    left, right = dm.stereo_matrix(stim["s_i"], stim["d_i"])
    return {"left_o": left, "right_o": right}


BLOCK = Block(["s_i", "d_i"], ["left_o", "right_o"], stimulus, model, SPACING)


@cocotb.test()
async def test_stream(dut):
    """Random and extreme inputs, bit-exact including saturation."""
    await check_stream(dut, BLOCK, SAMPLES, seed=1)


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset part way through, then a fresh stream."""
    await check_reset_mid_stream(dut, BLOCK, SAMPLES // 5, seed=2)


@pytest.mark.prod
def test_stereo_matrix_runner():
    """Build with NVC and run the cocotb tests in this module."""
    run_nvc("stereo_matrix", "stereo_matrix_tb", TB_DIR)
