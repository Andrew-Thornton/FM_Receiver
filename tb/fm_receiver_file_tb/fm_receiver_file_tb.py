"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : Python 3
-------------------------------------------------------------------------------
-- Description
--   Runs fm_receiver_file_tb.vhd in NVC on py_sim's 245.76 MSPS I/Q file
--   and writes what the RTL outputs as a WAV to listen to.
--
--     1. builds VHDL_Common, src/ and the testbench with NVC
--     2. streams the file through fm_receiver, one sample per clock. One
--        second of audio is 245.76 million clocks, so expect minutes.
--     3. writes py_sim/output_files/rtl_stereo_out.wav from the 48 kSPS
--        left/right
--     4. checks the RTL's decimated I/Q and left/right bit-exactly against
--        py_sim/decimation_model.py and py_sim/demodulation_model.py. That
--        model run needs ~6 GB of RAM for a 1 s file; --no-compare skips it.
--
--   Running, from the repo root
--       python tb/fm_receiver_file_tb/fm_receiver_file_tb.py
--       python tb/fm_receiver_file_tb/fm_receiver_file_tb.py --seconds 0.05
--       python tb/fm_receiver_file_tb/fm_receiver_file_tb.py \
--           --iq py_sim/raw_data_files/iq_245M_noisy.bin --wav rtl_noisy.wav
--       pytest -m long tb/fm_receiver_file_tb
--   FM_RX_FILE_SECONDS limits the pytest run as --seconds does.
--
--   Only numpy and the standard library are needed, plus nvc on the PATH.
-------------------------------------------------------------------------------
"""

import argparse
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

try:
    import pytest
    long_test = pytest.mark.long
except ImportError:             # run as a plain script, pytest not installed
    def long_test(function):
        return function

TB_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TB_DIR.parent / "common"))
from hdl_sources import PY_SIM_DIR, VHDL_COMMON_SOURCES, FM_SOURCES  # noqa: E402
sys.path.insert(0, str(PY_SIM_DIR))

TB_SOURCE     = TB_DIR / "fm_receiver_file_tb.vhd"
TB_TOPLEVEL   = "fm_receiver_file_tb"
BUILD_DIR     = TB_DIR / "sim_build"
AUDIO_BIN     = BUILD_DIR / "audio.bin"
DEC_BIN       = BUILD_DIR / "decimated.bin"
DEFAULT_IQ    = PY_SIM_DIR / "raw_data_files" / "iq_245M.bin"
DEFAULT_WAV   = PY_SIM_DIR / "output_files" / "rtl_stereo_out.wav"
INPUT_RATE_HZ = 245_760_000
AUDIO_RATE_HZ = 48_000


def nvc(*args):
    """Run nvc with the build directory's libraries visible."""
    cmd = ["nvc", "--std=2008", "-L", str(BUILD_DIR), *[str(a) for a in args]]
    subprocess.run(cmd, cwd=BUILD_DIR, check=True)


def build():
    """Analyse VHDL_Common into vhdl_common, then src/ and the testbench into work."""
    BUILD_DIR.mkdir(exist_ok=True)
    nvc(f"--work=vhdl_common:{BUILD_DIR / 'vhdl_common'}", "-a", *VHDL_COMMON_SOURCES)
    nvc(f"--work=work:{BUILD_DIR / 'work'}", "-a", *FM_SOURCES, TB_SOURCE)


def simulate(iq_file, max_samples):
    """Elaborate the testbench with its file generics and run it to the end."""
    nvc(f"--work=work:{BUILD_DIR / 'work'}",
        "-e",
        f"-gIQ_FILE={iq_file}",
        f"-gAUDIO_FILE={AUDIO_BIN}",
        f"-gDEC_FILE={DEC_BIN}",
        f"-gMAX_SAMPLES={max_samples}",
        TB_TOPLEVEL,
        "-r")


def read_pairs(path):
    """An interleaved int16 file as an (n, 2) int64 array."""
    return np.fromfile(path, dtype="<i2").astype(np.int64).reshape(-1, 2)


def write_wav(path, audio):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(AUDIO_RATE_HZ)
        wav.writeframes(audio.astype("<i2").tobytes())


def check_equal(name, got, expected):
    """Report whether got matches expected exactly; returns True if it does."""
    if len(got) != len(expected):
        print(f"  FAIL {name}: RTL gave {len(got)} samples, the model {len(expected)}")
        return False
    mismatches = np.nonzero(got != expected)[0]
    if len(mismatches):
        k = mismatches[0]
        print(f"  FAIL {name}: {len(mismatches)} of {len(got)} differ, first at {k}: "
              f"RTL {got[k]}, model {expected[k]}")
        return False
    print(f"  ok   {name}: {len(got):,} samples match the model bit-exactly")
    return True


def compare(iq_file, max_samples, dec, audio):
    """Run the py_sim models on the same input and compare with the RTL's outputs."""
    import decimation_model
    import demodulation_model

    count = 2 * max_samples if max_samples else -1
    raw = np.fromfile(iq_file, dtype="<i2", count=count)
    real_out, imag_out = decimation_model.decimate_iq(raw[0::2], raw[1::2])
    del raw
    model = demodulation_model.demodulate_iq(real_out, imag_out)

    ok = check_equal("decimated I", dec[:, 0], real_out)
    ok &= check_equal("decimated Q", dec[:, 1], imag_out)
    ok &= check_equal("left", audio[:, 0], model["left"])
    ok &= check_equal("right", audio[:, 1], model["right"])
    return ok


def run(iq_file=DEFAULT_IQ, wav_path=DEFAULT_WAV, seconds=None, check=True):
    """Build, simulate, write the WAV and optionally check against the models. Returns True if all passed."""
    iq_file = Path(iq_file).resolve()
    if not iq_file.exists():
        raise FileNotFoundError(f"{iq_file} not found, run py_sim/generate_fm_signal.py first")
    available = iq_file.stat().st_size // 4
    max_samples = min(available, round(seconds * INPUT_RATE_HZ)) if seconds else 0
    samples = max_samples or available
    print(f"Streaming {samples:,} samples ({samples / INPUT_RATE_HZ:.3f} s) of {iq_file.name} "
          f"through fm_receiver, {samples:,} clocks")

    start = time.monotonic()
    build()
    built = time.monotonic()
    simulate(iq_file, max_samples)
    simulated = time.monotonic()
    print(f"Build {built - start:.0f} s, simulation {simulated - built:.0f} s "
          f"({samples / max(simulated - built, 1e-9) / 1e6:.2f} M clocks/s)")

    audio = read_pairs(AUDIO_BIN)
    dec = read_pairs(DEC_BIN)
    write_wav(Path(wav_path), audio)
    peak = int(np.abs(audio).max()) if len(audio) else 0
    print(f"Wrote {wav_path}: {len(audio) / AUDIO_RATE_HZ:.3f} s of stereo at {AUDIO_RATE_HZ} Hz, "
          f"peak {peak} ({20 * np.log10(max(peak, 1) / 32767):.1f} dBFS)")

    if not check:
        return True
    print("Checking against the py_sim models...")
    ok = compare(iq_file, max_samples, dec, audio)
    print(f"Model check {'passed' if ok else 'FAILED'} in {time.monotonic() - simulated:.0f} s")
    return ok


@long_test
def test_fm_receiver_file():
    """The whole of py_sim's iq_245M.bin through the RTL, checked against the models."""
    seconds = os.environ.get("FM_RX_FILE_SECONDS")
    assert run(seconds=float(seconds) if seconds else None), "RTL outputs differ from the py_sim models"


def main():
    parser = argparse.ArgumentParser(
        description="Stream a 245.76 MSPS I/Q file through fm_receiver in NVC and write the audio as a WAV")
    parser.add_argument("--iq", type=Path, default=DEFAULT_IQ, help="245.76 MSPS interleaved int16 I/Q file")
    parser.add_argument("--wav", type=Path, default=DEFAULT_WAV, help="stereo WAV to write")
    parser.add_argument("--seconds", type=float, help="stream only this much of the input")
    parser.add_argument("--no-compare", action="store_true", help="skip the bit-exact model check")
    args = parser.parse_args()
    ok = run(args.iq, args.wav, args.seconds, check=not args.no_compare)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
