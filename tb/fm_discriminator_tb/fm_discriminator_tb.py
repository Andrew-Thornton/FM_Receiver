"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for fm_discriminator, mpx = angle(z[n] conj(z[n-1])).
--
--   Tests
--   -----
--   test_stream
--       Full-scale random I/Q, an FM tone and the corner values (zero, the
--       most negative input), checked bit-exactly against
--       demodulation_model.discriminate.
--   test_constant_frequency
--       Complex tones at fixed frequency offsets must give a constant MPX
--       of f / 120 kHz * 2**17, within the worst case of the input
--       rounding, the CORDIC residual and the output truncation (~5 LSB).
--       This checks the scaling independently of the model.
--   test_reset_mid_stream
--       A reset clears the previous sample, so a fresh stream matches the
--       model from zero.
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
SPACING = 2
FS_HZ   = dm.PKG["DEMOD_SAMPLE_RATE_HZ"]


def stimulus(n, rng):
    third = n // 3
    real = rng.integers(-2 ** 15, 2 ** 15, n)
    imag = rng.integers(-2 ** 15, 2 ** 15, n)
    phase = np.cumsum(2 * np.pi * 60e3 / FS_HZ * np.sin(2 * np.pi * 1e3 / FS_HZ * np.arange(n - third)))
    real[third:] = np.round(30000 * np.cos(phase))
    imag[third:] = np.round(30000 * np.sin(phase))
    corners = [(0, 0), (0, 0), (-2 ** 15, -2 ** 15), (-2 ** 15, 2 ** 15 - 1), (2 ** 15 - 1, -2 ** 15), (0, 0)]
    for k, (r, i) in enumerate(corners):
        real[third - len(corners) + k], imag[third - len(corners) + k] = r, i
    return {"real_i": real, "imag_i": imag}


def model(stim):
    return {"mpx_o": dm.discriminate(stim["real_i"], stim["imag_i"])}


BLOCK = Block(["real_i", "imag_i"], ["mpx_o"], stimulus, model, SPACING)


def fixed_block(stim):
    """BLOCK, always streaming `stim`."""
    return Block(BLOCK.inputs, BLOCK.outputs, lambda n, rng: stim, model, SPACING)


@cocotb.test()
async def test_stream(dut):
    """Random, FM and corner-case I/Q, bit-exact."""
    await check_stream(dut, BLOCK, SAMPLES, seed=1)


@cocotb.test()
async def test_constant_frequency(dut):
    """A tone at f Hz gives mpx = f / (fs/2) * 2**(MPX_W-1) on every sample."""
    tones = [30e3, -75e3, 1e3, 119e3]
    per_tone = 50
    n = np.arange(per_tone)
    real, imag, ideal = [], [], []
    for f in tones:
        z = 20000 * np.exp(2j * np.pi * f / FS_HZ * n)
        real += np.round(z.real).astype(int).tolist()
        imag += np.round(z.imag).astype(int).tolist()
        ideal += [f / (FS_HZ / 2) * 2 ** (dm.MPX_W - 1)] * per_tone
    stim = {"real_i": np.array(real), "imag_i": np.array(imag)}
    _, monitor = await check_stream(dut, fixed_block(stim), len(real), seed=0)

    got = monitor.array("mpx_o")
    # the first sample of each tone spans the jump from the previous tone
    keep = np.ones(len(got), dtype=bool)
    keep[::per_tone] = False
    error = np.abs(got[keep] - np.array(ideal)[keep])

    # Worst case, in MPX LSBs: rounding each I/Q sample moves its angle by up
    # to (sqrt(2)/2)/amplitude rad, twice per difference; the CORDIC leaves up
    # to atan(2**-(ITERATIONS-1)) rad; taking the top MPX_W bits floors by < 1.
    lsb_per_rad = 2 ** (dm.MPX_W - 1) / np.pi
    bound = (2 * (np.sqrt(2) / 2) / 20000 + np.arctan(2.0 ** -(dm.CORDIC_ITERATIONS - 1))) * lsb_per_rad + 1
    dut._log.info(f"constant frequency: worst error {error.max():.2f} LSB of {dm.MPX_W} bits, bound {bound:.2f}")
    assert error.max() <= bound, (
        f"MPX off the ideal f/(fs/2)*2**{dm.MPX_W - 1} by {error.max():.2f} LSB, more than the {bound:.2f} LSB bound"
    )


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset part way through clears the previous sample."""
    await check_reset_mid_stream(dut, BLOCK, SAMPLES // 3, seed=2)


@pytest.mark.prod
def test_fm_discriminator_runner():
    """Build with NVC and run the cocotb tests in this module."""
    run_nvc("fm_discriminator", "fm_discriminator_tb", TB_DIR)
