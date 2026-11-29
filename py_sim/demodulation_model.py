"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : Python 3
-------------------------------------------------------------------------------
-- Description
--   Bit-exact model of the FM stereo demodulator (src/fm_demodulate.vhd),
--   one function per RTL block:
--
--     I/Q 240k -> discriminate -> MPX -> pilot_pll -> (MPX, sin 2theta)
--              -> mix -> S = MPX, D = MPX * sin 2theta
--              -> deemphasis (S and D) -> fir_decimate (S and D, to 48k)
--              -> stereo_matrix -> left, right
--
--   Integer arithmetic throughout, with the RTL's floor shifts (>> on numpy
--   int64 and Python ints is an arithmetic shift like numeric_std
--   shift_right), its wrap-around widths and its saturation.
--
--   Constants come from src/fm_demod_pkg.vhd, written by
--   design_demod_filters.py, and the CORDIC's rotation table from
--   VHDL_Common's atan2_cordic.vhd, so neither is copied here.
-------------------------------------------------------------------------------
"""

import math
import re
from pathlib import Path

import numpy as np

REPO_ROOT    = Path(__file__).resolve().parents[1]
FM_DEMOD_PKG = REPO_ROOT / "src" / "fm_demod_pkg.vhd"
ATAN2_CORDIC = REPO_ROOT / "sub" / "VHDL_Common" / "src" / "dsp" / "atan2_cordic.vhd"

INPUT_DATA_W      = 16    # I/Q from the decimation chain
OUTPUT_DATA_W     = 16    # left / right
CORDIC_ITERATIONS = 16
CORDIC_OUTPUT_W   = 32    # atan2_cordic phase_o, 2**31 would be +pi
PLL_INTEG_W       = 48    # pilot_pll integrator width


# ---------------------------------------------------------------------------
# Constants from the VHDL
# ---------------------------------------------------------------------------

def _read_package():
    text = FM_DEMOD_PKG.read_text()
    consts = {name: int(value) for name, value in
              re.findall(r"constant\s+(\w+)\s*:\s*(?:natural|positive)\s*:=\s*(\d+)\s*;", text)}
    match = re.search(r"constant\s+AUDIO_LPF_COEF\s*:[^;]*?:=(.*?);", text, re.S)
    coef = np.array([int(v) for v in re.findall(r"to_signed\(\s*(-?\d+)\s*,", match.group(1))],
                    dtype=np.int64)
    assert len(coef) == consts["AUDIO_LPF_TAPS"], "AUDIO_LPF_COEF length does not match AUDIO_LPF_TAPS"
    return consts, coef


PKG, AUDIO_LPF_COEF = _read_package()
MPX_W = PKG["MPX_W"]


def _cordic_table(iterations, output_w):
    """atan2_cordic's theta_table: ATAN_OVER_PI rounded half up, as its to_phase does."""
    text = ATAN2_CORDIC.read_text()
    block = re.search(r"constant\s+ATAN_OVER_PI\s*:[^:]*:=\s*\((.*?)\);", text, re.S).group(1)
    values = [float(v) for v in re.findall(r"[-+]?\d[\d.]*(?:e[-+]?\d+)?", block)]
    assert iterations <= len(values), "more CORDIC iterations than ATAN_OVER_PI entries"
    return [math.floor(v * 2 ** (output_w - 1) + 0.5) for v in values[:iterations]]


CORDIC_TABLE = _cordic_table(CORDIC_ITERATIONS, CORDIC_OUTPUT_W)


def _sin_lut(bits, width):
    """pilot_pll's table: round(A * sin(2 pi k / 2**bits)), halves away from zero as math_real.round."""
    amplitude = float(2 ** (width - 1) - 1)
    lut = []
    for k in range(2 ** bits):
        v = amplitude * math.sin(2 * math.pi * k / 2 ** bits)
        lut.append(int(math.copysign(math.floor(abs(v) + 0.5), v)))
    return lut


SIN_LUT = _sin_lut(PKG["SIN_LUT_BITS"], PKG["SIN_LUT_W"])


def wrap(x, width):
    """Two's complement wrap into width bits, for Python ints or int64 arrays."""
    half = 1 << (width - 1)
    return ((x + half) & ((1 << width) - 1)) - half


def saturate(x, width):
    limit = 1 << (width - 1)
    return np.clip(x, -limit, limit - 1)


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------

def atan2_cordic(real, imag):
    """Vectorised atan2_cordic.vhd: phase in units of pi, CORDIC_OUTPUT_W bits."""
    x = np.asarray(real, dtype=np.int64).copy()
    y = np.asarray(imag, dtype=np.int64).copy()
    zero = (x == 0) & (y == 0)
    guard = (0 if CORDIC_ITERATIONS <= 1 else (CORDIC_ITERATIONS - 1).bit_length()) + 1

    folded = x < 0
    x = np.where(folded, -x, x) << guard
    y = np.where(folded, -y, y) << guard
    theta = np.zeros_like(x)
    for i, step in enumerate(CORDIC_TABLE):
        above = y > 0
        x, y = (np.where(above, x + (y >> i), x - (y >> i)),
                np.where(above, y - (x >> i), y + (x >> i)))
        theta = np.where(above, theta + step, theta - step)

    theta = wrap(theta + np.where(folded, 1 << (CORDIC_OUTPUT_W - 1), 0), CORDIC_OUTPUT_W)
    theta[zero] = 0
    return theta


def discriminate(real, imag):
    """
    fm_discriminator.vhd: angle(z[n] * conj(z[n-1])) as MPX_W bits, the top
    bits of the CORDIC phase. z[-1] is 0 after reset, so mpx[0] is 0.
    """
    r = np.asarray(real, dtype=np.int64)
    i = np.asarray(imag, dtype=np.int64)
    pr = np.concatenate(([0], r[:-1]))
    pi = np.concatenate(([0], i[:-1]))
    c_real = r * pr + i * pi
    c_imag = i * pr - r * pi
    return atan2_cordic(c_real, c_imag) >> (CORDIC_OUTPUT_W - MPX_W)


def pilot_pll(mpx, trace=False):
    """
    pilot_pll.vhd: returns sub[n] = sin(2 theta[n]), the 38 kHz subcarrier
    for sample n. With trace, also returns a dict of theta, lp and integ.
    """
    bits     = PKG["SIN_LUT_BITS"]
    size     = 1 << bits
    quarter  = size >> 2
    freq     = PKG["PILOT_FREQ_WORD"]
    lpf      = PKG["PILOT_LPF_SHIFT"]
    kp       = PKG["PILOT_KP_SHIFT"]
    ki       = PKG["PILOT_KI_SHIFT"]
    lut      = SIN_LUT
    mask32   = (1 << 32) - 1

    theta = lp = integ = 0
    sub = np.empty(len(mpx), dtype=np.int64)
    if trace:
        log = {"theta": np.empty(len(mpx), dtype=np.int64),
               "lp": np.empty(len(mpx), dtype=np.int64),
               "integ": np.empty(len(mpx), dtype=np.int64)}
    for n, m in enumerate(np.asarray(mpx, dtype=np.int64).tolist()):
        index = theta >> (32 - bits)
        cos   = lut[(index + quarter) & (size - 1)]
        sub[n] = lut[(theta >> (31 - bits)) & (size - 1)]
        if trace:
            log["theta"][n] = theta
        pd    = m * cos
        lp    = lp + ((pd - lp) >> lpf)
        integ = wrap(integ + lp, PLL_INTEG_W)
        theta = (theta + freq + (lp >> kp) + (integ >> ki)) & mask32
        if trace:
            log["lp"][n], log["integ"][n] = lp, integ
    return (sub, log) if trace else sub


def mix(mpx, sub):
    """stereo_mixer.vhd: S = MPX, D = (MPX * sub) >> (SIN_LUT_W - 1)."""
    mpx = np.asarray(mpx, dtype=np.int64)
    return mpx.copy(), (mpx * np.asarray(sub, dtype=np.int64)) >> (PKG["SIN_LUT_W"] - 1)


def deemphasis(x):
    """deemphasis_filter.vhd: y += alpha * (x - y), with DEEMPH_FRAC_BITS extra LSBs on y."""
    alpha = PKG["DEEMPH_ALPHA"]
    alpha_bits = PKG["DEEMPH_ALPHA_BITS"]
    frac = PKG["DEEMPH_FRAC_BITS"]
    y = 0
    out = np.empty(len(x), dtype=np.int64)
    for n, v in enumerate(np.asarray(x, dtype=np.int64).tolist()):
        y = y + ((((v << frac) - y) * alpha) >> alpha_bits)
        out[n] = y >> frac
    return out


def fir_decimate(x):
    """
    fir_decimator.vhd: the audio low-pass, output after every
    AUDIO_DECIMATION'th input, shifted for unity gain and saturated.
    """
    d = PKG["AUDIO_DECIMATION"]
    full_rate = np.convolve(np.asarray(x, dtype=np.int64), AUDIO_LPF_COEF)[: len(x)]
    return saturate(full_rate[d - 1::d] >> PKG["AUDIO_LPF_GAIN_BITS"], MPX_W)


def stereo_matrix(s, d):
    """stereo_matrix.vhd: droop-corrected D, then L, R = (S +- D) >> OUTPUT_SHIFT, saturated."""
    s = np.asarray(s, dtype=np.int64)
    d_corr = (np.asarray(d, dtype=np.int64) * PKG["DROOP_GAIN"]) >> PKG["DROOP_BITS"]
    shift = PKG["OUTPUT_SHIFT"]
    return (saturate((s + d_corr) >> shift, OUTPUT_DATA_W),
            saturate((s - d_corr) >> shift, OUTPUT_DATA_W))


def demodulate_iq(real, imag):
    """The whole of fm_demodulate.vhd. Returns a dict of every block's output."""
    mpx = discriminate(real, imag)
    sub = pilot_pll(mpx)
    s_raw, d_raw = mix(mpx, sub)
    s_de, d_de = deemphasis(s_raw), deemphasis(d_raw)
    s48, d48 = fir_decimate(s_de), fir_decimate(d_de)
    left, right = stereo_matrix(s48, d48)
    return {"mpx": mpx, "sub": sub, "s_raw": s_raw, "d_raw": d_raw,
            "s_de": s_de, "d_de": d_de, "s48": s48, "d48": d48,
            "left": left, "right": right}
