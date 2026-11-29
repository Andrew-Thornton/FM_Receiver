"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for deemphasis_filter, y += alpha * (x - y).
--
--   Tests
--   -----
--   test_stream
--       Full-scale random steps held for random lengths, checked
--       bit-exactly against demodulation_model.deemphasis.
--   test_step_response
--       A step must reach 1 - 1/e of its height after fs * tau = 12 samples,
--       within 1%, the time constant the package's alpha was designed for.
--   test_reset_mid_stream
--       A reset clears y, so a fresh stream matches the model from zero.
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

SAMPLES = 6000
SPACING = 3
TAU_SAMPLES = round(dm.PKG["DEMOD_SAMPLE_RATE_HZ"] * 50e-6)     # 12
STEP = 100000


def stimulus(n, rng):
    levels = rng.integers(-2 ** (dm.MPX_W - 1), 2 ** (dm.MPX_W - 1), n // 20 + 1)
    lengths = rng.integers(1, 40, len(levels))
    x = np.repeat(levels, lengths)[:n]
    return {"data_i": np.pad(x, (0, n - len(x)), mode="edge")}


def model(stim):
    return {"data_o": dm.deemphasis(stim["data_i"])}


BLOCK = Block(["data_i"], ["data_o"], stimulus, model, SPACING)


@cocotb.test()
async def test_stream(dut):
    """Full-scale random steps, bit-exact."""
    await check_stream(dut, BLOCK, SAMPLES, seed=1)


@cocotb.test()
async def test_step_response(dut):
    """The step response has a 50 us time constant."""
    step = np.full(10 * TAU_SAMPLES, STEP)
    fixed = Block(BLOCK.inputs, BLOCK.outputs, lambda n, rng: {"data_i": step}, model, SPACING)
    _, monitor = await check_stream(dut, fixed, len(step), seed=0)

    y = monitor.array("data_o")
    reached = y[TAU_SAMPLES - 1] / STEP
    dut._log.info(f"step reached {reached:.4f} of its height after {TAU_SAMPLES} samples (1 - 1/e = 0.6321)")
    assert abs(reached - (1 - np.exp(-1))) < 0.01, f"step reached {reached:.4f} after one time constant"


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset part way through clears y."""
    await check_reset_mid_stream(dut, BLOCK, SAMPLES // 5, seed=2)


@pytest.mark.prod
def test_deemphasis_filter_runner():
    """Build with NVC and run the cocotb tests in this module."""
    run_nvc("deemphasis_filter", "deemphasis_filter_tb", TB_DIR)
