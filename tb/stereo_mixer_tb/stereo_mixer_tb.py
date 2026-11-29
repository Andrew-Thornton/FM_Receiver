"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for stereo_mixer: s = mpx, d = (mpx * sub) >> 15.
--
--   Tests
--   -----
--   test_stream
--       Full-scale random MPX and subcarrier values, including the extremes,
--       checked bit-exactly against demodulation_model.mix.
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
SUB_MAX = 2 ** (dm.PKG["SIN_LUT_W"] - 1) - 1     # the table never gives -2**15


def stimulus(n, rng):
    mpx = rng.integers(-2 ** (dm.MPX_W - 1), 2 ** (dm.MPX_W - 1), n)
    sub = rng.integers(-SUB_MAX, SUB_MAX + 1, n)
    extremes = [(-2 ** (dm.MPX_W - 1), SUB_MAX), (-2 ** (dm.MPX_W - 1), -SUB_MAX),
                (2 ** (dm.MPX_W - 1) - 1, SUB_MAX), (2 ** (dm.MPX_W - 1) - 1, -SUB_MAX), (0, 0)]
    for k, (m, s) in enumerate(extremes):
        mpx[k], sub[k] = m, s
    return {"mpx_i": mpx, "sub_i": sub}


def model(stim):
    s, d = dm.mix(stim["mpx_i"], stim["sub_i"])
    return {"s_o": s, "d_o": d}


BLOCK = Block(["mpx_i", "sub_i"], ["s_o", "d_o"], stimulus, model, SPACING)


@cocotb.test()
async def test_stream(dut):
    """Random and extreme inputs, bit-exact."""
    await check_stream(dut, BLOCK, SAMPLES, seed=1)


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset part way through, then a fresh stream."""
    await check_reset_mid_stream(dut, BLOCK, SAMPLES // 5, seed=2)


@pytest.mark.prod
def test_stereo_mixer_runner():
    """Build with NVC and run the cocotb tests in this module."""
    run_nvc("stereo_mixer", "stereo_mixer_tb", TB_DIR)
