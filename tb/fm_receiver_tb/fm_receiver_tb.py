"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for fm_receiver: the 245.76 MSPS -> 240 kSPS polyphase
--   decimation chain that feeds the FM demodulator.
--
--   Every 240 kSPS output on dec_real_o / dec_imag_o is checked bit-exactly
--   against py_sim/decimation_model.py. py_sim/decimate.py uses the same
--   model, so the Python simulation and the RTL decimate identically.
--
--   Tests
--   -----
--   test_channel_filter
--       Three complex tones plus a little noise, one sample per clock:
--         wanted     +41.25 kHz      passband
--         adjacent  +198.75 kHz      one channel away, aliases to -41.25 kHz
--         far       -30.00375 MHz    a station far down the band, aliases
--                                    to -3.75 kHz
--       Every output must match the model, one every 1024 clocks. After the
--       start-up transient the wanted tone must pass within 0.05 dB and the
--       other two must be at least 80 dB down.
--   test_reset_mid_stream
--       Random samples, a reset part way through, then a fresh stream whose
--       outputs must match the model started from zero. This shows srst_i
--       reaches every stage.
--   test_multiplier_count
--       Every stage is a polyphase_decimator_symmetrical with the multiplier
--       count VHDL_Common's model gives for its coefficients and
--       CLOCKS_PER_INPUT, so the chain uses the symmetric, zero-skipping form.
--   test_i2s_outputs
--       The I2S pins to the amplifiers run at bclk = clk / 80 (3.072 MHz)
--       with 64 bclk per 48 kHz frame, and send silence through the startup
--       mute. i2s_transmitter_tb checks the I2S itself.
--   test_py_sim_capture (local only)
--       Drives the start of py_sim/raw_data_files/iq_245M.bin and checks it
--       bit-exactly. Skipped unless FM_RX_IQ_SAMPLES is set to the number of
--       input samples to drive (1024 per output).
--
--   Running
--   -------
--   From the repo root:
--       pytest -m prod                         every prod testbench
--       pytest tb/fm_receiver_tb               this testbench only
--       WAVES=1 pytest tb/fm_receiver_tb       also writes sim_build/wave.fst
--       FM_RX_IQ_SAMPLES=262144 pytest tb/fm_receiver_tb
--                                              adds the py_sim capture test
-------------------------------------------------------------------------------
"""

import os
import sys
from pathlib import Path

import numpy as np

import pytest
import cocotb
from cocotb.clock    import Clock
from cocotb.triggers import RisingEdge, ReadOnly, ClockCycles
from cocotb.utils    import get_sim_time

TB_DIR       = Path(__file__).resolve().parent
REPO_ROOT    = TB_DIR.parents[1]                  # tb/fm_receiver_tb -> repo root
PY_SIM_DIR   = REPO_ROOT / "py_sim"
IQ_FILE      = PY_SIM_DIR / "raw_data_files" / "iq_245M.bin"

VHDL_COMMON_TB = REPO_ROOT / "sub" / "VHDL_Common" / "tb" / "polyphase_decimator_tb"

sys.path.insert(0, str(PY_SIM_DIR))
sys.path.insert(0, str(VHDL_COMMON_TB))
sys.path.insert(0, str(TB_DIR.parent / "common"))
from stream_harness import run_nvc  # noqa: E402
from decimation_model import (  # noqa: E402
    decimate_iq, DECIMATION, INPUT_RATE_HZ, OUTPUT_RATE_HZ, STAGE_FILTERS, COEFFICIENT_SETS,
)
from polyphase_decimator_model import symmetrical_multipliers  # noqa: E402

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CLOCK_PERIOD_PS = 4068          # ~245.76 MHz
RESET_CYCLES    = 10
DRAIN_CYCLES    = 1024          # the chain's latency after its last input is ~120 clocks

# test_channel_filter: bin-centred tones over ANALYSIS_OUTPUTS outputs, so each
# lands in a single FFT bin with a rectangular window
SETTLE_OUTPUTS   = 32           # chain delay is ~19 outputs
ANALYSIS_OUTPUTS = 128          # 1875 Hz bins at 240 kSPS
TONE_AMPLITUDE   = 8000         # per tone, three tones stay clear of overflow
NOISE_SIGMA      = 32
BIN_HZ           = OUTPUT_RATE_HZ / ANALYSIS_OUTPUTS
WANTED_HZ        = 22 * BIN_HZ            # +41.25 kHz
ADJACENT_HZ      = 106 * BIN_HZ           # +198.75 kHz -> -41.25 kHz
FAR_HZ           = -16002 * BIN_HZ        # -30.00375 MHz -> -3.75 kHz
PASSBAND_TOLERANCE_DB = 0.05
MIN_REJECTION_DB      = 80.0

# test_reset_mid_stream
PRE_RESET_SAMPLES = 6001        # odd, and not a multiple of any stage's decimation
RESET_STREAM_OUTPUTS = 40
RANDOM_SIGMA      = 3000
RANDOM_LIMIT      = 12000
SEED              = 2026


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class OutputMonitor:
    """Records the clock cycle, I and Q of every dec_vld_o pulse."""

    def __init__(self, dut):
        self.cycles = []
        self.real   = []
        self.imag   = []
        self._task  = cocotb.start_soon(self._run(dut))

    async def _run(self, dut):
        while True:
            await RisingEdge(dut.dec_vld_o)
            await ReadOnly()
            self.cycles.append(round(get_sim_time(unit="ps") / CLOCK_PERIOD_PS))
            self.real.append(dut.dec_real_o.value.to_signed())
            self.imag.append(dut.dec_imag_o.value.to_signed())

    def stop(self):
        self._task.cancel()


async def start(dut):
    """Start the clock, drive idle inputs and reset the DUT."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_PS, unit="ps").start())
    dut.real_i.value = 0
    dut.imag_i.value = 0
    dut.vld_i.value  = 0
    await reset(dut)


async def reset(dut):
    """Hold srst_i for RESET_CYCLES clocks with vld_i low."""
    dut.vld_i.value  = 0
    dut.srst_i.value = 1
    await ClockCycles(dut.clk_i, RESET_CYCLES)
    dut.srst_i.value = 0


async def drive(dut, real, imag):
    """Drive one I/Q sample per clock, as the RFDC does, then idle."""
    dut.vld_i.value = 1
    for r, i in zip(real.tolist(), imag.tolist()):
        dut.real_i.value = r
        dut.imag_i.value = i
        await RisingEdge(dut.clk_i)
    dut.vld_i.value  = 0
    dut.real_i.value = 0
    dut.imag_i.value = 0


def check_outputs(dut, monitor, real, imag):
    """Outputs must match the model exactly, one every DECIMATION clocks."""
    expected_real, expected_imag = decimate_iq(real, imag)
    got_real = np.array(monitor.real, dtype=np.int64)
    got_imag = np.array(monitor.imag, dtype=np.int64)

    assert len(got_real) == len(expected_real), (
        f"expected {len(expected_real)} outputs for {len(real)} inputs, got {len(got_real)}"
    )
    for name, got, expected in [("I", got_real, expected_real), ("Q", got_imag, expected_imag)]:
        mismatches = np.nonzero(got != expected)[0]
        assert len(mismatches) == 0, (
            f"{len(mismatches)} of {len(expected)} {name} outputs differ from the model, first at "
            f"output {mismatches[0]}: got {got[mismatches[0]]}, expected {expected[mismatches[0]]}"
        )

    spacing = set(np.diff(monitor.cycles).tolist())
    assert spacing <= {DECIMATION}, f"outputs were {sorted(spacing)} clocks apart, expected {DECIMATION}"
    dut._log.info(f"{len(got_real)} I/Q outputs match the model bit-exactly, {DECIMATION} clocks apart")


def complex_tone(freq_hz, amplitude, n):
    """amplitude * exp(j 2 pi f t) at the input rate."""
    t = np.arange(n) / INPUT_RATE_HZ
    return amplitude * np.exp(2j * np.pi * freq_hz * t)


def to_iq(x, rng=None, sigma=0.0):
    """Round a complex signal, plus optional Gaussian noise, to int64 I and Q."""
    if rng is not None:
        x = x + rng.normal(0.0, sigma, len(x)) + 1j * rng.normal(0.0, sigma, len(x))
    return np.round(x.real).astype(np.int64), np.round(x.imag).astype(np.int64)


def bin_amplitude(spectrum, freq_hz):
    """Tone amplitude in the FFT bin freq_hz lands in after decimation."""
    k = int(round(freq_hz / BIN_HZ)) % ANALYSIS_OUTPUTS
    return np.abs(spectrum[k])


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_channel_filter(dut):
    """Wanted, adjacent and far tones: bit-exact, and the chain is a channel filter."""
    await start(dut)

    n = (SETTLE_OUTPUTS + ANALYSIS_OUTPUTS) * DECIMATION
    rng = np.random.default_rng(SEED)
    signal = (complex_tone(WANTED_HZ, TONE_AMPLITUDE, n)
              + complex_tone(ADJACENT_HZ, TONE_AMPLITUDE, n)
              + complex_tone(FAR_HZ, TONE_AMPLITUDE, n))
    real, imag = to_iq(signal, rng, NOISE_SIGMA)

    monitor = OutputMonitor(dut)
    await drive(dut, real, imag)
    await ClockCycles(dut.clk_i, DRAIN_CYCLES)
    monitor.stop()

    check_outputs(dut, monitor, real, imag)

    z = (np.array(monitor.real, dtype=np.float64)
         + 1j * np.array(monitor.imag, dtype=np.float64))[SETTLE_OUTPUTS:]
    spectrum = np.fft.fft(z) / ANALYSIS_OUTPUTS

    gain_db = 20 * np.log10(bin_amplitude(spectrum, WANTED_HZ) / TONE_AMPLITUDE)
    dut._log.info(f"wanted   {WANTED_HZ / 1e3:+9.2f} kHz passes at {gain_db:+.4f} dB")
    assert abs(gain_db) <= PASSBAND_TOLERANCE_DB, (
        f"wanted tone gain {gain_db:+.4f} dB, expected within ±{PASSBAND_TOLERANCE_DB} dB"
    )

    for name, freq_hz in [("adjacent", ADJACENT_HZ), ("far", FAR_HZ)]:
        rejection_db = 20 * np.log10(TONE_AMPLITUDE / max(bin_amplitude(spectrum, freq_hz), 1e-12))
        dut._log.info(f"{name:8s} {freq_hz / 1e3:+9.2f} kHz rejected by {rejection_db:.1f} dB")
        assert rejection_db >= MIN_REJECTION_DB, (
            f"{name} tone rejected by {rejection_db:.1f} dB, expected at least {MIN_REJECTION_DB} dB"
        )

    dc = spectrum[0]
    dut._log.info(f"DC offset from truncation: I {dc.real:+.2f} LSB, Q {dc.imag:+.2f} LSB")


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset part way through clears every stage's delay lines, pipeline and phase."""
    await start(dut)
    rng = np.random.default_rng(SEED + 1)

    def random_iq(n):
        x = np.clip(rng.normal(0.0, RANDOM_SIGMA, (2, n)), -RANDOM_LIMIT, RANDOM_LIMIT)
        return np.round(x[0]).astype(np.int64), np.round(x[1]).astype(np.int64)

    await drive(dut, *random_iq(PRE_RESET_SAMPLES))
    await reset(dut)

    real, imag = random_iq(RESET_STREAM_OUTPUTS * DECIMATION)
    monitor = OutputMonitor(dut)
    await drive(dut, real, imag)
    await ClockCycles(dut.clk_i, DRAIN_CYCLES)
    monitor.stop()

    check_outputs(dut, monitor, real, imag)


@cocotb.test()
async def test_multiplier_count(dut):
    """Each stage is a polyphase_decimator_symmetrical with its expected multiplier count."""
    total = 0
    for stage, name in enumerate(STAGE_FILTERS):
        coefficients, _ = COEFFICIENT_SETS[name]
        expected = symmetrical_multipliers(coefficients, 2 ** stage)
        for instance in ("i_dec_real", "i_dec_imag"):
            got = len(getattr(dut.decimation_stage_g[stage], instance).mult_terms)
            assert got == expected, (
                f"stage {stage} ({name}) {instance} has {got} multipliers, "
                f"expected {expected} for polyphase_decimator_symmetrical"
            )
        total += 2 * expected
        dut._log.info(f"stage {stage} {name:5s} CLOCKS_PER_INPUT={2 ** stage:3d}: "
                      f"{expected} multipliers each for I and Q")
    dut._log.info(f"{total} multipliers in the decimation chain")


@cocotb.test()
async def test_i2s_outputs(dut):
    """The I2S pins run at 3.072 MHz / 48 kHz and stay silent through the startup mute."""
    await start(dut)
    audio_rate_hz = 48_000
    frame_bclks = 64
    bclk_div = INPUT_RATE_HZ // (audio_rate_hz * frame_bclks)

    rises, lrclk, data = [], [], []
    for _ in range(3 * frame_bclks + 1):
        await RisingEdge(dut.i2s_bclk_o)
        rises.append(round(get_sim_time(unit="ps")))
        lrclk.append(int(dut.i2s_lrclk_o.value))
        data.append(int(dut.i2s_data_o.value))

    periods = set(np.diff(rises).tolist())
    assert periods == {bclk_div * CLOCK_PERIOD_PS}, (
        f"i2s_bclk_o periods {sorted(periods)} ps, expected clk / {bclk_div}"
    )
    lr = np.array(lrclk)
    starts = np.nonzero((lr[:-1] == 1) & (lr[1:] == 0))[0]
    assert len(starts) >= 2 and set(np.diff(starts).tolist()) == {frame_bclks}, (
        f"i2s_lrclk_o frames are not {frame_bclks} bclk long"
    )
    assert not any(data), "i2s_data_o is not silent during the startup mute"
    dut._log.info(f"I2S: bclk = clk / {bclk_div}, {frame_bclks} bclk per frame, silent while muted")


@cocotb.test(skip=os.environ.get("FM_RX_IQ_SAMPLES") is None)
async def test_py_sim_capture(dut):
    """The start of the py_sim FM signal, checked bit-exactly (local only)."""
    assert IQ_FILE.exists(), f"{IQ_FILE} not found, run py_sim/generate_fm_signal.py first"
    n = int(os.environ["FM_RX_IQ_SAMPLES"]) // DECIMATION * DECIMATION
    raw = np.fromfile(IQ_FILE, dtype=np.int16, count=2 * n).astype(np.int64)
    real, imag = raw[0::2], raw[1::2]
    dut._log.info(f"driving {len(real):,} samples of {IQ_FILE.name}")

    await start(dut)
    monitor = OutputMonitor(dut)
    await drive(dut, real, imag)
    await ClockCycles(dut.clk_i, DRAIN_CYCLES)
    monitor.stop()

    check_outputs(dut, monitor, real, imag)


# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

@pytest.mark.prod
def test_fm_receiver_runner():
    """Build fm_receiver with NVC and run the cocotb tests in this module."""
    run_nvc("fm_receiver", "fm_receiver_tb", TB_DIR)
