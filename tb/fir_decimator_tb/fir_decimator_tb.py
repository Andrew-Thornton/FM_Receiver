"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for fir_decimator with its default generics, the 15 kHz
--   audio low-pass decimating 240 kHz to 48 kHz from fm_demod_pkg.
--
--   Every test drives inputs at the minimum spacing,
--   ceil((TAPS + 1) / DECIMATION) clocks, so each output's multiplies only
--   just fit before the next one starts.
--
--   Tests
--   -----
--   test_stream
--       Full-scale random inputs, which also drive the output into
--       saturation, checked bit-exactly against
--       demodulation_model.fir_decimate.
--   test_tones
--       A 1 kHz tone must pass within 0.1 dB and the 19 kHz pilot must be
--       at least 70 dB down, checked against the ideal rather than the
--       model.
--   test_reset_mid_stream
--       A reset part way through: samples from before it must count as
--       zero, as the model's x[n < 0] = 0.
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
DECIMATION = dm.PKG["AUDIO_DECIMATION"]
TAPS       = dm.PKG["AUDIO_LPF_TAPS"]
SPACING    = -(-(TAPS + 1) // DECIMATION)
SAMPLES    = 3000
DRAIN      = TAPS + 16


def stimulus(n, rng):
    return {"data_i": rng.integers(-2 ** (dm.MPX_W - 1), 2 ** (dm.MPX_W - 1), n)}


def model(stim):
    return {"data_o": dm.fir_decimate(stim["data_i"])}


BLOCK = Block(["data_i"], ["data_o"], stimulus, model, SPACING, DRAIN)


def tone_amplitude(x, freq_hz, fs):
    t = np.arange(len(x)) / fs
    return 2 * abs(np.mean(x * np.exp(-2j * np.pi * freq_hz * t)))


@cocotb.test()
async def test_stream(dut):
    """Full-scale random inputs at the minimum spacing, bit-exact."""
    dut._log.info(f"{TAPS} taps, one input every {SPACING} clocks")
    await check_stream(dut, BLOCK, SAMPLES, seed=1)


@cocotb.test()
async def test_tones(dut):
    """1 kHz passes, the 19 kHz pilot is removed."""
    n = 9600
    t = np.arange(n) / FS_HZ
    amplitude = 50000
    x = np.round(amplitude * np.sin(2 * np.pi * 1e3 * t) + amplitude * np.sin(2 * np.pi * 19e3 * t))
    fixed = Block(BLOCK.inputs, BLOCK.outputs, lambda n, rng: {"data_i": x}, model, SPACING, DRAIN)
    _, monitor = await check_stream(dut, fixed, n, seed=0)

    # After the filter has filled, analyse a whole number of cycles of both
    # tones (48 outputs is 1 cycle of 1 kHz and 19 of 19 kHz at 48 kHz), so
    # neither leaks into the other's measurement
    fs_out = FS_HZ / DECIMATION
    start = TAPS // DECIMATION + 1
    y = monitor.array("data_o")[start:].astype(np.float64)
    y = y[: len(y) // 48 * 48]
    gain_db = 20 * np.log10(tone_amplitude(y, 1e3, fs_out) / amplitude)
    pilot_db = 20 * np.log10(max(tone_amplitude(y, 19e3, fs_out), 1e-9) / amplitude)

    h = dm.AUDIO_LPF_COEF / 2 ** dm.PKG["AUDIO_LPF_GAIN_BITS"]
    design_db = 20 * np.log10(abs(np.sum(h * np.exp(-2j * np.pi * 1e3 / FS_HZ * np.arange(TAPS)))))
    dut._log.info(f"1 kHz {gain_db:+.4f} dB (coefficients give {design_db:+.4f} dB), 19 kHz {pilot_db:.1f} dB")
    assert abs(gain_db) < 0.1, f"1 kHz passed at {gain_db:+.3f} dB"
    assert abs(gain_db - design_db) < 0.01, f"1 kHz gain {gain_db:+.4f} dB, the coefficients give {design_db:+.4f} dB"
    assert pilot_db < -70, f"19 kHz only {pilot_db:.1f} dB down"


@cocotb.test()
async def test_reset_mid_stream(dut):
    """Samples from before a reset count as zero."""
    await check_reset_mid_stream(dut, BLOCK, SAMPLES // 3, seed=2)


@pytest.mark.prod
def test_fir_decimator_runner():
    """Build with NVC and run the cocotb tests in this module."""
    run_nvc("fir_decimator", "fir_decimator_tb", TB_DIR)
