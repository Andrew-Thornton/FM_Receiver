"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for pilot_pll, the 19 kHz pilot PLL that gives the
--   38 kHz stereo subcarrier.
--
--   The stimulus is an MPX made sample by sample: a 10% pilot, stereo
--   tones on L+R and on the 38 kHz subcarrier, and a little noise.
--
--   Tests
--   -----
--   test_stream
--       sub_o and mpx_o checked bit-exactly against
--       demodulation_model.pilot_pll.
--   test_locks
--       A pilot 2 Hz high with its phase 2.5 rad off the NCO's start. After
--       40 ms, sub_o must be sin(2 x pilot phase) within 20 mrad, checked
--       against the ideal subcarrier rather than the model.
--   test_reset_mid_stream
--       A reset clears the NCO and loop filter, so a fresh stream matches
--       the model from zero.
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

FS_HZ      = dm.PKG["DEMOD_SAMPLE_RATE_HZ"]
FULL_DEV   = 75e3 / (FS_HZ / 2) * 2 ** (dm.MPX_W - 1)     # MPX LSBs at 75 kHz deviation
SPACING    = 6
SAMPLES    = 12000                                       # 50 ms
LOCK_AFTER = 0.040                                       # s
MAX_PHASE_ERROR = 0.020                                  # rad


def make_mpx(n, rng, pilot_hz=19e3, pilot_phase=0.0):
    """MPX LSBs: 0.45 (L+R) + 0.45 (L-R) sin(2 pilot) + 0.1 pilot + noise."""
    t = np.arange(n) / FS_HZ
    p = 2 * np.pi * pilot_hz * t + pilot_phase
    left, right = np.sin(2 * np.pi * 1e3 * t), 0.5 * np.sin(2 * np.pi * 7e3 * t)
    mpx = 0.45 * (left + right) * 0.5 + 0.45 * (left - right) * 0.5 * np.sin(2 * p) + 0.1 * np.sin(p)
    return np.round(mpx * FULL_DEV + rng.normal(0, 100, n)).astype(np.int64)


def stimulus(n, rng):
    return {"mpx_i": make_mpx(n, rng, pilot_phase=rng.uniform(-np.pi, np.pi))}


def model(stim):
    return {"mpx_o": stim["mpx_i"], "sub_o": dm.pilot_pll(stim["mpx_i"])}


BLOCK = Block(["mpx_i"], ["mpx_o", "sub_o"], stimulus, model, SPACING)


@cocotb.test()
async def test_stream(dut):
    """A pilot with stereo audio, bit-exact."""
    await check_stream(dut, BLOCK, SAMPLES, seed=1)


@cocotb.test()
async def test_locks(dut):
    """The subcarrier locks to twice the pilot's phase."""
    pilot_hz, pilot_phase = 19e3 + 2.0, 2.5
    n = int(0.060 * FS_HZ)
    mpx = make_mpx(n, np.random.default_rng(3), pilot_hz, pilot_phase)
    fixed = Block(BLOCK.inputs, BLOCK.outputs, lambda n, rng: {"mpx_i": mpx}, model, SPACING)
    _, monitor = await check_stream(dut, fixed, n, seed=0)

    k0 = int(LOCK_AFTER * FS_HZ)
    sub = monitor.array("sub_o")[k0:].astype(np.float64)
    ideal_phase = 2 * (2 * np.pi * pilot_hz * np.arange(k0, n) / FS_HZ + pilot_phase)
    # sub = A sin(ideal + err), so sum(sub * exp(-j ideal)) ~ (A N / 2j) exp(j err)
    error = np.angle(np.sum(sub * np.exp(-1j * ideal_phase))) + np.pi / 2
    error = (error + np.pi) % (2 * np.pi) - np.pi
    dut._log.info(f"subcarrier phase error after {LOCK_AFTER * 1e3:.0f} ms: {error * 1e3:+.2f} mrad")
    assert abs(error) < MAX_PHASE_ERROR, f"subcarrier {error * 1e3:+.1f} mrad off twice the pilot phase"


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset part way through clears the NCO and loop filter."""
    await check_reset_mid_stream(dut, BLOCK, SAMPLES // 4, seed=2)


@pytest.mark.prod
def test_pilot_pll_runner():
    """Build with NVC and run the cocotb tests in this module."""
    run_nvc("pilot_pll", "pilot_pll_tb", TB_DIR)
