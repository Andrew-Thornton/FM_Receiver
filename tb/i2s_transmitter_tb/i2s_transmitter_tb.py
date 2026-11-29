"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for i2s_transmitter, the stereo I2S master that feeds
--   the MAX98357A amplifiers.
--
--   I2SReceiver decodes bclk_o / lrclk_o / data_o as a standard I2S
--   receiver does: it samples on each rising bclk, a left word starts on
--   the first rising edge after lrclk falls, and each word's MSB arrives one
--   bclk after its lrclk edge. expected_frames() models which held pair each
--   frame must carry: the latest one to arrive in [previous frame start,
--   this frame start), or silence if none did or the frame is muted.
--
--   Every test checks:
--     * each decoded frame, bit-exactly against expected_frames()
--     * the zero padding below each DATA_W bit sample
--     * bclk period = BCLK_DIV clocks and 2*SLOT_W bclk per frame
--     * data_o and lrclk_o only change as bclk_o falls
--
--   The runner sets MUTE_FRAMES = 3, so the startup mute is checked too.
--
--   Tests
--   -----
--   test_regular
--       One pair per frame period, as the demodulator delivers them,
--       including full-scale and bit-pattern samples. Once unmuted every
--       pair must go out exactly once, in order.
--   test_irregular
--       Random gaps from a third of a frame to two frames, so some frames
--       get no pair (silence) and some get two (the latest wins).
--   test_same_clock_as_frame_start
--       Pairs arriving on exactly the clock a frame starts must wait for the
--       next frame.
--   test_reset_mid_stream
--       A reset part way through restarts the frames and the mute.
-------------------------------------------------------------------------------
"""

import sys
from pathlib import Path

import numpy as np
import pytest
import cocotb
from cocotb.triggers import RisingEdge, FallingEdge, Edge, Timer, ClockCycles
from cocotb.utils import get_sim_time

TB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TB_DIR.parent / "common"))
from stream_harness import start, reset, run_nvc, CLOCK_PERIOD_PS  # noqa: E402

MUTE_FRAMES = 3
SEED = 2026


def now_ps():
    """Simulation time in whole ps; get_sim_time returns a float that can be a hair off."""
    return round(get_sim_time(unit="ps"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class Config:
    """The DUT's generics."""

    def __init__(self, dut):
        self.data_w      = int(dut.DATA_W.value)
        self.slot_w      = int(dut.SLOT_W.value)
        self.bclk_div    = int(dut.BCLK_DIV.value)
        self.mute_frames = int(dut.MUTE_FRAMES.value)
        self.frame_clocks = self.bclk_div * 2 * self.slot_w


class I2SReceiver:
    """
    Samples lrclk_o and data_o on every rising bclk_o, and records when
    bclk_o falls and when data_o / lrclk_o change, to check the timing.
    """

    def __init__(self, dut):
        self.dut = dut
        self.samples = []           # (time ps, lrclk, data) at each rising bclk
        self.falls = []             # times bclk falls
        self.changes = []           # times data_o or lrclk_o change
        self._tasks = [cocotb.start_soon(self._sample()),
                       cocotb.start_soon(self._falls()),
                       cocotb.start_soon(self._changes(dut.data_o)),
                       cocotb.start_soon(self._changes(dut.lrclk_o))]

    async def _sample(self):
        while True:
            await RisingEdge(self.dut.bclk_o)
            self.samples.append((now_ps(), int(self.dut.lrclk_o.value), int(self.dut.data_o.value)))

    async def _falls(self):
        while True:
            await FallingEdge(self.dut.bclk_o)
            self.falls.append(now_ps())

    async def _changes(self, signal):
        while True:
            await Edge(signal)
            self.changes.append(now_ps())

    def stop(self):
        for task in self._tasks:
            task.cancel()

    def frames(self, config):
        """
        Decode every complete frame: returns a list of (load time ps, left,
        right). The load time is the falling bclk that started the frame.
        """
        frames = []
        s = self.samples
        n = 2 * config.slot_w
        for k in range(1, len(s) - n):
            if not (s[k - 1][1] == 1 and s[k][1] == 0):
                continue
            lrclk = [s[k + j][1] for j in range(n)]
            assert lrclk == [0] * config.slot_w + [1] * config.slot_w, (
                f"frame at {s[k][0]} ps: lrclk not low for {config.slot_w} bclk then high for {config.slot_w}"
            )
            bits = [s[k + 1 + j][2] for j in range(n)]           # one bclk after the lrclk edge
            words = []
            for word in (bits[:config.slot_w], bits[config.slot_w:]):
                assert not any(word[config.data_w:]), f"frame at {s[k][0]} ps: padding bits are not zero"
                value = int("".join(map(str, word[:config.data_w])), 2)
                words.append(value - (1 << config.data_w) if value >> (config.data_w - 1) else value)
            load_ps = s[k][0] - (config.bclk_div // 2) * CLOCK_PERIOD_PS
            frames.append((load_ps, words[0], words[1]))
        return frames

    def check_timing(self, dut, config):
        """bclk period, frame length, and data/lrclk changing only as bclk falls."""
        rises = np.array([t for t, _, _ in self.samples])
        periods = set(np.diff(rises).tolist())
        assert periods == {config.bclk_div * CLOCK_PERIOD_PS}, (
            f"bclk periods {sorted(periods)} ps, expected {config.bclk_div * CLOCK_PERIOD_PS}"
        )
        lr = np.array([lrclk for _, lrclk, _ in self.samples])
        starts = np.nonzero((lr[:-1] == 1) & (lr[1:] == 0))[0]
        lengths = set(np.diff(starts).tolist())
        assert lengths <= {2 * config.slot_w}, f"frames of {sorted(lengths)} bclk, expected {2 * config.slot_w}"
        stray = set(self.changes) - set(self.falls)
        assert not stray, f"data_o / lrclk_o changed while bclk_o was not falling, at {sorted(stray)[:5]} ps"
        dut._log.info(f"bclk = clk / {config.bclk_div}, {2 * config.slot_w} bclk per frame, "
                      f"data and lrclk change only as bclk falls")


def expected_frames(frame_loads, pairs, mute_frames):
    """
    The pair each frame carries: the latest to arrive at or after the
    previous frame's load and before this one's, silence if none did or if
    the frame is one of the first mute_frames. pairs are (time ps, left,
    right), timed at the clock edge that registered vld_i.
    """
    expected = []
    previous = -1
    for f, load in enumerate(frame_loads):
        arrived = [(left, right) for t, left, right in pairs if previous <= t < load]
        previous = load
        expected.append((0, 0) if f < mute_frames or not arrived else arrived[-1])
    return expected


def check_frames(dut, config, receiver, pairs, frames_since_reset=0):
    """Compare the decoded frames with the model, return them."""
    frames = receiver.frames(config)
    assert frames, "no complete frames decoded"
    loads = [t for t, _, _ in frames]
    expected = expected_frames(loads, pairs, max(config.mute_frames - frames_since_reset, 0))
    got = [(left, right) for _, left, right in frames]
    mismatches = [f for f, (g, e) in enumerate(zip(got, expected)) if g != e]
    assert not mismatches, (
        f"{len(mismatches)} of {len(got)} frames differ from the model, first frame {mismatches[0]}: "
        f"got {got[mismatches[0]]}, expected {expected[mismatches[0]]}"
    )
    dut._log.info(f"{len(got)} frames match the model bit-exactly "
                  f"({sum(1 for e in expected if e != (0, 0))} carrying audio)")
    return got


async def send(dut, left, right, gap_clocks):
    """
    Wait gap_clocks from the previous edge, then present one pair with vld_i
    high for one clock. Returns the time of the edge that registers it.
    """
    await Timer(CLOCK_PERIOD_PS * (gap_clocks - 1) + CLOCK_PERIOD_PS // 2, unit="ps")
    dut.left_i.value  = int(left)
    dut.right_i.value = int(right)
    dut.vld_i.value   = 1
    await RisingEdge(dut.clk_i)
    t = now_ps()
    dut.vld_i.value = 0
    return t


def make_samples(config, n, rng):
    """Random pairs led by the extremes and bit patterns that catch bit-order mistakes."""
    lo, hi = -(1 << (config.data_w - 1)), (1 << (config.data_w - 1)) - 1
    special = [(hi, lo), (lo, hi), (0x5555, -0x5556), (1, -1), (-2, 2), (0x0F0F, 0x70F0)]
    pairs = special + [tuple(p) for p in rng.integers(lo, hi + 1, (max(n - len(special), 0), 2))]
    return pairs[:n]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_regular(dut):
    """One pair per frame: once unmuted, every pair goes out exactly once, in order."""
    config = Config(dut)
    await start(dut, ["left_i", "right_i"])
    receiver = I2SReceiver(dut)
    await RisingEdge(dut.clk_i)

    samples = make_samples(config, 30, np.random.default_rng(SEED))
    pairs = []
    first_gap = 1234
    for k, (left, right) in enumerate(samples):
        t = await send(dut, left, right, first_gap if k == 0 else config.frame_clocks)
        pairs.append((t, left, right))
    await ClockCycles(dut.clk_i, 2 * config.frame_clocks)
    receiver.stop()

    receiver.check_timing(dut, config)
    got = check_frames(dut, config, receiver, pairs)
    audio = [g for g in got if g != (0, 0)]
    sent = [(left, right) for left, right in samples]
    assert audio == sent[len(sent) - len(audio):], "the unmuted pairs are not the input pairs in order"
    dut._log.info(f"after the {config.mute_frames} muted frames, all {len(audio)} later pairs went out once, in order")


@cocotb.test()
async def test_irregular(dut):
    """Random gaps: frames with no pair are silent, frames with two take the latest."""
    config = Config(dut)
    await start(dut, ["left_i", "right_i"])
    receiver = I2SReceiver(dut)
    rng = np.random.default_rng(SEED + 1)
    await RisingEdge(dut.clk_i)

    pairs = []
    for left, right in make_samples(config, 60, rng):
        gap = int(rng.integers(config.frame_clocks // 3, 2 * config.frame_clocks))
        pairs.append((await send(dut, left, right, gap), left, right))
    await ClockCycles(dut.clk_i, 2 * config.frame_clocks)
    receiver.stop()

    receiver.check_timing(dut, config)
    check_frames(dut, config, receiver, pairs)


@cocotb.test()
async def test_same_clock_as_frame_start(dut):
    """A pair registered on the clock a frame starts is sent in the next frame."""
    config = Config(dut)
    await start(dut, ["left_i", "right_i"])
    receiver = I2SReceiver(dut)

    # find a frame start: the falling bclk after which lrclk is low
    while True:
        await FallingEdge(dut.bclk_o)
        await Timer(1, unit="ps")
        if int(dut.lrclk_o.value) == 0:
            break
    frame_start = now_ps() - 1

    pairs = []
    samples = make_samples(config, 2 * config.mute_frames + 10, np.random.default_rng(SEED + 2))
    for k, (left, right) in enumerate(samples):
        target = frame_start + (k + 1) * config.frame_clocks * CLOCK_PERIOD_PS
        if k % 2:                                    # every other pair lands mid-frame instead
            target -= (config.frame_clocks // 2) * CLOCK_PERIOD_PS
        now = now_ps()
        await Timer(target - now - CLOCK_PERIOD_PS // 2, unit="ps")
        dut.left_i.value, dut.right_i.value, dut.vld_i.value = int(left), int(right), 1
        await RisingEdge(dut.clk_i)
        pairs.append((now_ps(), left, right))
        dut.vld_i.value = 0
    await ClockCycles(dut.clk_i, 2 * config.frame_clocks)
    receiver.stop()

    receiver.check_timing(dut, config)
    check_frames(dut, config, receiver, pairs)


@cocotb.test()
async def test_reset_mid_stream(dut):
    """A reset restarts the frames and the startup mute."""
    config = Config(dut)
    await start(dut, ["left_i", "right_i"])
    rng = np.random.default_rng(SEED + 3)
    await RisingEdge(dut.clk_i)
    for left, right in make_samples(config, 7, rng):
        await send(dut, left, right, config.frame_clocks)
    await ClockCycles(dut.clk_i, config.frame_clocks // 3)
    await reset(dut)

    receiver = I2SReceiver(dut)
    pairs = []
    for k, (left, right) in enumerate(make_samples(config, 12, rng)):
        pairs.append((await send(dut, left, right, 777 if k == 0 else config.frame_clocks), left, right))
    await ClockCycles(dut.clk_i, 2 * config.frame_clocks)
    receiver.stop()

    receiver.check_timing(dut, config)
    check_frames(dut, config, receiver, pairs)


# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

@pytest.mark.prod
def test_i2s_transmitter_runner():
    """Build with NVC and run the cocotb tests in this module, with a 3 frame mute."""
    run_nvc("i2s_transmitter", "i2s_transmitter_tb", TB_DIR, parameters={"MUTE_FRAMES": MUTE_FRAMES})
