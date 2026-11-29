"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   Shared helpers for the FM_Receiver testbenches.
--
--   The blocks all stream samples with a one clock vld_i pulse and answer
--   with a one clock vld_o pulse. drive() presents one sample every
--   `spacing` clocks, Monitor records the outputs on each vld_o pulse, and
--   check_equal() compares them bit-exactly with a model.
--
--   drive() writes each sample half a clock before the edge that samples it
--   and then sleeps on a Timer, so Python only wakes twice per sample
--   whatever the spacing. That keeps the 1024-clock-per-sample demodulator
--   fast to simulate.
--
--   run_nvc() builds VHDL_Common and every FM_Receiver source with NVC and
--   runs a cocotb test module, for the prod-marked pytest runners.
-------------------------------------------------------------------------------
"""

import os
import sys
from pathlib import Path

import numpy as np

import cocotb
from cocotb.clock    import Clock
from cocotb.triggers import RisingEdge, FallingEdge, ReadOnly, Timer, ClockCycles

REPO_ROOT  = Path(__file__).resolve().parents[2]       # tb/common -> repo root
SRC_DIR    = REPO_ROOT / "src"
COMMON_SRC = REPO_ROOT / "sub" / "VHDL_Common" / "src"
PY_SIM_DIR = REPO_ROOT / "py_sim"

if str(PY_SIM_DIR) not in sys.path:
    sys.path.insert(0, str(PY_SIM_DIR))

CLOCK_PERIOD_PS = 4068          # ~245.76 MHz
RESET_CYCLES    = 10

VHDL_COMMON_SOURCES = [
    COMMON_SRC / "common_pkg" / "common_types_pkg.vhd",
    COMMON_SRC / "dsp" / "math_utils_pkg.vhd",
    COMMON_SRC / "dsp" / "fir_filter_pkg.vhd",
    COMMON_SRC / "dsp" / "polyphase_decimator_symmetrical.vhd",
    COMMON_SRC / "dsp" / "complex_mult.vhd",
    COMMON_SRC / "dsp" / "atan2_cordic.vhd",
]

# FM_Receiver sources in dependency order
FM_SOURCES = [
    SRC_DIR / "fm_demod_pkg.vhd",
    SRC_DIR / "fm_discriminator.vhd",
    SRC_DIR / "pilot_pll.vhd",
    SRC_DIR / "stereo_mixer.vhd",
    SRC_DIR / "deemphasis_filter.vhd",
    SRC_DIR / "fir_decimator.vhd",
    SRC_DIR / "stereo_matrix.vhd",
    SRC_DIR / "fm_demodulate.vhd",
    SRC_DIR / "fm_receiver.vhd",
]


# ---------------------------------------------------------------------------
# Simulation helpers
# ---------------------------------------------------------------------------

async def start(dut, inputs):
    """Start the clock, drive the inputs and vld_i low, and reset the DUT."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_PS, unit="ps").start())
    for name in inputs:
        getattr(dut, name).value = 0
    await reset(dut)


async def reset(dut):
    """Hold srst_i for RESET_CYCLES clocks with vld_i low."""
    dut.vld_i.value  = 0
    dut.srst_i.value = 1
    await ClockCycles(dut.clk_i, RESET_CYCLES)
    dut.srst_i.value = 0


async def drive(dut, inputs, spacing):
    """
    Drive inputs, a dict of port name -> sequence, one sample every
    `spacing` clocks with vld_i high for one clock.
    """
    columns = {name: np.asarray(values, dtype=np.int64).tolist() for name, values in inputs.items()}
    handles = {name: getattr(dut, name) for name in inputs}
    n = len(next(iter(columns.values())))
    gap_ps = CLOCK_PERIOD_PS * (spacing - 1) + CLOCK_PERIOD_PS // 2

    await FallingEdge(dut.clk_i)
    for k in range(n):
        for name, handle in handles.items():
            handle.value = columns[name][k]
        dut.vld_i.value = 1
        await RisingEdge(dut.clk_i)
        if spacing > 1:
            dut.vld_i.value = 0
            await Timer(gap_ps, unit="ps")
    dut.vld_i.value = 0


class Monitor:
    """Records the named signals of `scope` (default the DUT) on each rising edge of its vld."""

    def __init__(self, dut, names, vld="vld_o", scope=None):
        scope = dut if scope is None else scope
        self._handles = {name: getattr(scope, name) for name in names}
        self._vld     = getattr(scope, vld)
        self.values   = {name: [] for name in names}
        self._task    = cocotb.start_soon(self._run())

    async def _run(self):
        while True:
            await RisingEdge(self._vld)
            await ReadOnly()
            for name, handle in self._handles.items():
                self.values[name].append(handle.value.to_signed())

    def stop(self):
        self._task.cancel()

    def array(self, name):
        return np.array(self.values[name], dtype=np.int64)


def check_equal(dut, name, got, expected):
    """got must equal expected element for element."""
    got = np.asarray(got, dtype=np.int64)
    expected = np.asarray(expected, dtype=np.int64)
    assert len(got) == len(expected), f"{name}: expected {len(expected)} outputs, got {len(got)}"
    mismatches = np.nonzero(got != expected)[0]
    assert len(mismatches) == 0, (
        f"{name}: {len(mismatches)} of {len(expected)} outputs differ from the model, first at "
        f"{mismatches[0]}: got {got[mismatches[0]]}, expected {expected[mismatches[0]]}"
    )
    dut._log.info(f"{name}: {len(got)} outputs match the model bit-exactly")


class Block:
    """
    How to test one streaming block: its input and output ports, a
    stimulus(n, rng) -> {input: values}, a model(stimulus) -> {output:
    values}, the input spacing in clocks and the clocks to wait for the last
    output.
    """

    def __init__(self, inputs, outputs, stimulus, model, spacing, drain=64):
        self.inputs   = inputs
        self.outputs  = outputs
        self.stimulus = stimulus
        self.model    = model
        self.spacing  = spacing
        self.drain    = drain


async def check_stream(dut, block, n, seed):
    """Stream n samples from reset and check every output against the model."""
    await start(dut, block.inputs)
    stimulus = block.stimulus(n, np.random.default_rng(seed))
    monitor = Monitor(dut, block.outputs)
    await drive(dut, stimulus, block.spacing)
    await ClockCycles(dut.clk_i, block.drain)
    monitor.stop()

    expected = block.model(stimulus)
    for name in block.outputs:
        check_equal(dut, name, monitor.array(name), expected[name])
    return stimulus, monitor


async def check_reset_mid_stream(dut, block, n, seed):
    """
    Stream an odd number of samples, reset part way, then check a fresh
    stream against the model started from zero.
    """
    await start(dut, block.inputs)
    rng = np.random.default_rng(seed)
    await drive(dut, block.stimulus(n // 2 + 1, rng), block.spacing)
    await reset(dut)

    stimulus = block.stimulus(n, rng)
    monitor = Monitor(dut, block.outputs)
    await drive(dut, stimulus, block.spacing)
    await ClockCycles(dut.clk_i, block.drain)
    monitor.stop()

    expected = block.model(stimulus)
    for name in block.outputs:
        check_equal(dut, name, monitor.array(name), expected[name])


# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

def run_nvc(toplevel, test_module, tb_dir, extra_env=None):
    """Build VHDL_Common and the FM_Receiver sources with NVC, then run test_module on toplevel."""
    from cocotb_tools.runner import get_runner

    runner = get_runner("nvc")
    build_dir = Path(tb_dir) / "sim_build"

    runner.build(
        sources=VHDL_COMMON_SOURCES,
        hdl_library="vhdl_common",
        build_args=["--std=2008"],
        build_dir=build_dir,
    )
    runner.build(
        sources=FM_SOURCES,
        hdl_toplevel=toplevel,
        build_args=["--std=2008"],
        build_dir=build_dir,
    )
    runner.test(
        hdl_toplevel=toplevel,
        test_module=test_module,
        test_dir=build_dir,
        extra_env=extra_env or {},
        test_args=["--wave=wave.fst"] if os.environ.get("WAVES") == "1" else [],
    )
