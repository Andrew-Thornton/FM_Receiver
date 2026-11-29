"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for fm_demodulate, 240 kSPS FM I/Q to 48 kSPS left and
--   right.
--
--   The stimulus is FM whose phase is the exact integral of an MPX made of
--   tones, as a broadcast's is:
--       MPX = 0.45 (L+R) + 0.45 (L-R) sin(2 theta) + 0.1 sin(theta)
--   at +-75 kHz peak deviation, with theta the 19 kHz pilot's phase. The
--   discriminator then sees the same sinc droop a real signal gives, which
--   the stereo matrix corrects.
--
--   Every test checks the discriminator's MPX (probed inside the DUT) and
--   every left/right output bit-exactly against
--   py_sim/demodulation_model.py. Samples arrive every SPACING = 64 clocks,
--   not every 1024 as in fm_receiver, to keep the simulation short; the
--   design only needs 41.
--
--   Tests
--   -----
--   test_stereo_tones
--       L = 1 kHz, R = 3 kHz, each at half scale. After the pilot PLL has
--       locked (60 ms), checked against the ideal rather than the model:
--         * each tone's level matches its de-emphasis and low-pass response
--           within 0.1 dB
--         * at least 60 dB of separation in each direction
--         * the 19 kHz pilot at least 70 dB below the tones
--   test_mono_no_pilot
--       A mono broadcast, no pilot: left and right must agree within 32 LSB
--       while the PLL free-runs.
--   test_reset_mid_stream
--       A reset part way through, then a fresh stream matching the model
--       from zero.
--   test_py_sim_capture (local only)
--       Drives py_sim/raw_data_files/decimated_data_240kHz.bin from
--       py_sim/decimate.py. Skipped unless FM_DEMOD_SAMPLES is set to the
--       number of 240 kSPS samples to drive.
--
--   Running
--   -------
--   From the repo root:
--       pytest -m prod                          every prod testbench
--       pytest tb/fm_demodulate_tb              this testbench only
--       FM_DEMOD_SAMPLES=48000 pytest tb/fm_demodulate_tb
--                                               adds the py_sim capture test
-------------------------------------------------------------------------------
"""

import os
import sys
from pathlib import Path

import numpy as np
import pytest
import cocotb
from cocotb.triggers import ClockCycles

TB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TB_DIR.parent / "common"))
from stream_harness import (  # noqa: E402
    start, reset, drive, Monitor, check_equal, run_nvc, PY_SIM_DIR,
)
import demodulation_model as dm  # noqa: E402

FS_HZ        = dm.PKG["DEMOD_SAMPLE_RATE_HZ"]
AUDIO_HZ     = FS_HZ // dm.PKG["AUDIO_DECIMATION"]
DEVIATION_HZ = 75e3
AMPLITUDE    = 8000                  # I/Q magnitude
SPACING      = 64
DRAIN        = 400
SETTLE_S     = 0.060                 # PLL lock and filter fill
IQ_FILE      = PY_SIM_DIR / "raw_data_files" / "decimated_data_240kHz.bin"

# full-scale L (or R) alone gives (S + D) >> 2 = 0.9 * 75 kHz in MPX LSBs / 4
FULL_SCALE_OUT = 0.9 * DEVIATION_HZ / (FS_HZ / 2) * 2 ** (dm.MPX_W - 1) / 2 ** dm.PKG["OUTPUT_SHIFT"]


# ---------------------------------------------------------------------------
# Stimulus
# ---------------------------------------------------------------------------

def mpx_terms(left, right, pilot=True, pilot_phase=1.3):
    """
    left, right: lists of (amplitude, Hz) tones. Returns the MPX as a list of
    (amplitude, Hz, phase) terms of a * sin(2 pi f t + phase).
    """
    terms = [(0.45 * a, f, 0.0) for a, f in left + right]
    sub = 2 * pilot_phase + np.pi / 2          # sin(wf t) sin(w38 t + 2p) as cosines
    for sign, channel in ((1, left), (-1, right)):
        for a, f in channel:
            terms += [(sign * 0.225 * a, 38e3 - f, sub), (-sign * 0.225 * a, 38e3 + f, sub)]
    if pilot:
        terms.append((0.1, 19e3, pilot_phase))
    return terms


def fm_iq(terms, n):
    """I/Q of the FM, its phase the exact integral of 2 pi * 75 kHz * MPX."""
    t = np.arange(n) / FS_HZ
    phase = np.zeros(n)
    for a, f, p in terms:
        phase -= DEVIATION_HZ * a / f * np.cos(2 * np.pi * f * t + p)
    z = AMPLITUDE * np.exp(1j * phase)
    return np.round(z.real).astype(np.int64), np.round(z.imag).astype(np.int64)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def run_and_check(dut, real, imag):
    """Drive real/imag, check the MPX and left/right bit-exactly, return (left, right)."""
    mpx_monitor = Monitor(dut, ["mpx_o"], scope=dut.u_discriminator)
    out_monitor = Monitor(dut, ["left_o", "right_o"], vld="b_vld_o")
    await drive(dut, {"real_i": real, "imag_i": imag}, SPACING)
    await ClockCycles(dut.clk_i, DRAIN)
    mpx_monitor.stop()
    out_monitor.stop()

    expected = dm.demodulate_iq(real, imag)
    check_equal(dut, "mpx", mpx_monitor.array("mpx_o"), expected["mpx"])
    check_equal(dut, "left_o", out_monitor.array("left_o"), expected["left"])
    check_equal(dut, "right_o", out_monitor.array("right_o"), expected["right"])
    return out_monitor.array("left_o").astype(np.float64), out_monitor.array("right_o").astype(np.float64)


def tone_amplitude(x, freq_hz):
    t = np.arange(len(x)) / AUDIO_HZ
    return 2 * abs(np.mean(x * np.exp(-2j * np.pi * freq_hz * t)))


def expected_gain(freq_hz):
    """The de-emphasis and audio low-pass responses at freq_hz, as in the RTL."""
    alpha = dm.PKG["DEEMPH_ALPHA"] / 2 ** dm.PKG["DEEMPH_ALPHA_BITS"]
    w = 2 * np.pi * freq_hz / FS_HZ
    deemph = alpha / abs(1 - (1 - alpha) * np.exp(-1j * w))
    h = dm.AUDIO_LPF_COEF / 2 ** dm.PKG["AUDIO_LPF_GAIN_BITS"]
    lpf = abs(np.sum(h * np.exp(-1j * w * np.arange(len(h)))))
    return deemph * lpf * np.sinc(freq_hz / FS_HZ)


def settled(x):
    """The output after SETTLE_S, trimmed to whole cycles of 1, 3 and 19 kHz (48 samples)."""
    x = x[int(SETTLE_S * AUDIO_HZ):]
    return x[: len(x) // 48 * 48]


def db(ratio):
    return 20 * np.log10(max(ratio, 1e-12))


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_stereo_tones(dut):
    """1 kHz on the left, 3 kHz on the right: levels, separation and pilot rejection."""
    await start(dut, ["real_i", "imag_i"])
    tone_level = 0.5
    real, imag = fm_iq(mpx_terms([(tone_level, 1e3)], [(tone_level, 3e3)]), int(0.100 * FS_HZ))
    left, right = await run_and_check(dut, real, imag)
    left, right = settled(left), settled(right)

    for name, chan, other, f in (("left", left, right, 1e3), ("right", right, left, 3e3)):
        level = tone_amplitude(chan, f)
        ideal = tone_level * FULL_SCALE_OUT * expected_gain(f)
        error_db = db(level / ideal)
        separation_db = db(level / tone_amplitude(other, f))
        pilot_db = db(tone_amplitude(chan, 19e3) / level)
        dut._log.info(f"{name:5s} {f / 1e3:g} kHz: level {level:7.1f} (ideal {ideal:7.1f}, {error_db:+.3f} dB), "
                      f"separation {separation_db:.1f} dB, 19 kHz pilot {pilot_db:.1f} dB")
        assert abs(error_db) < 0.1, f"{name} level {error_db:+.3f} dB off its ideal"
        assert separation_db > 60, f"only {separation_db:.1f} dB of separation into the other channel"
        assert pilot_db < -70, f"pilot only {pilot_db:.1f} dB below the {name} tone"


@cocotb.test()
async def test_mono_no_pilot(dut):
    """A mono broadcast without a pilot gives the same audio on both channels."""
    await start(dut, ["real_i", "imag_i"])
    real, imag = fm_iq(mpx_terms([(0.5, 1e3)], [(0.5, 1e3)], pilot=False), int(0.040 * FS_HZ))
    left, right = await run_and_check(dut, real, imag)

    k = int(0.020 * AUDIO_HZ)
    worst = np.max(np.abs(left[k:] - right[k:]))
    dut._log.info(f"mono: left and right differ by at most {worst:.0f} LSB")
    assert worst <= 32, f"left and right differ by {worst:.0f} LSB on a mono broadcast"


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset part way through clears every block."""
    await start(dut, ["real_i", "imag_i"])
    terms = mpx_terms([(0.5, 2e3)], [(0.3, 5e3)])
    real, imag = fm_iq(terms, 2001)
    await drive(dut, {"real_i": real, "imag_i": imag}, SPACING)
    await reset(dut)

    real, imag = fm_iq(mpx_terms([(0.5, 1e3)], [(0.5, 3e3)], pilot_phase=-2.0), 6000)
    await run_and_check(dut, real, imag)


@cocotb.test(skip=os.environ.get("FM_DEMOD_SAMPLES") is None)
async def test_py_sim_capture(dut):
    """The start of py_sim's decimated FM, checked bit-exactly (local only)."""
    assert IQ_FILE.exists(), f"{IQ_FILE} not found, run py_sim/decimate.py first"
    n = int(os.environ["FM_DEMOD_SAMPLES"])
    raw = np.fromfile(IQ_FILE, dtype=np.int16, count=2 * n).astype(np.int64)
    dut._log.info(f"driving {len(raw) // 2:,} samples of {IQ_FILE.name}")
    await start(dut, ["real_i", "imag_i"])
    await run_and_check(dut, raw[0::2], raw[1::2])


# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

@pytest.mark.prod
def test_fm_demodulate_runner():
    """Build fm_demodulate with NVC and run the cocotb tests in this module."""
    run_nvc("fm_demodulate", "fm_demodulate_tb", TB_DIR)
