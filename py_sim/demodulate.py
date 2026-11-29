"""
FM Stereo Demodulation of the Decimated IQ
==========================================
Input:  raw_data_files/decimated_data_240kHz.bin (from decimate.py)
Format: interleaved int16 [real, imag, real, imag, ...]
Rate:   240 kHz
Model:  demodulation_model.py, bit-exact with src/fm_demodulate.vhd:
        discriminator -> pilot PLL -> stereo mixer -> 50 us de-emphasis
        -> 15 kHz low-pass and decimate by 5 -> stereo matrix
Output: output_files/stereo_out.wav and mono_out.wav at 48 kHz, the exact
        16 bit samples the FPGA would produce
"""

import os
import sys

import numpy as np
import matplotlib.pyplot as plt
from scipy.io import wavfile

import demodulation_model as dm

# =============================================================================
# Configuration
# =============================================================================

FILE_PATH  = "./raw_data_files/decimated_data_240kHz.bin"
INPUT_RATE = dm.PKG["DEMOD_SAMPLE_RATE_HZ"]                  # 240 kHz
AUDIO_RATE = INPUT_RATE // dm.PKG["AUDIO_DECIMATION"]        # 48 kHz

# MPX LSBs to Hz of deviation: +-2**(MPX_W-1) is +-INPUT_RATE/2
MPX_TO_HZ = (INPUT_RATE / 2) / 2 ** (dm.MPX_W - 1)

os.makedirs("./output_files", exist_ok=True)
os.makedirs("./sim_images", exist_ok=True)

# =============================================================================
# Load IQ
# =============================================================================

if not os.path.exists(FILE_PATH):
    print(f"ERROR: File not found: {FILE_PATH}")
    sys.exit(1)

raw = np.fromfile(FILE_PATH, dtype=np.int16)
real_in = raw[0::2]
imag_in = raw[1::2]

print(f"Loaded {len(real_in):,} IQ samples")
print(f"Sample rate = {INPUT_RATE/1e3:.1f} kHz")

# =============================================================================
# Demodulate with the bit-exact model of the RTL
# =============================================================================

print("Demodulating (bit-exact model of fm_demodulate.vhd)...")
out = dm.demodulate_iq(real_in, imag_in)

mpx_hz = out["mpx"] * MPX_TO_HZ
left   = out["left"].astype(np.int16)
right  = out["right"].astype(np.int16)
mono   = ((out["left"] + out["right"]) >> 1).astype(np.int16)

# skip the first ms, while the decimation filters fill and the I/Q is near zero
print(f"  peak deviation : {np.max(np.abs(mpx_hz[INPUT_RATE // 1000:])) / 1e3:.1f} kHz (after the first ms)")
print(f"  audio samples  : {len(left):,} @ {AUDIO_RATE / 1e3:.0f} kHz")
print(f"  left  peak     : {np.max(np.abs(out['left']))}  ({20 * np.log10(max(np.max(np.abs(out['left'])), 1) / 32767):.1f} dBFS)")
print(f"  right peak     : {np.max(np.abs(out['right']))}  ({20 * np.log10(max(np.max(np.abs(out['right'])), 1) / 32767):.1f} dBFS)")

# =============================================================================
# Save WAVs
# =============================================================================

print("Saving WAV files...")

mono_path = "./output_files/mono_out.wav"
wavfile.write(mono_path, AUDIO_RATE, mono)
print(f"Saved mono WAV: {mono_path}")

stereo_path = "./output_files/stereo_out.wav"
wavfile.write(stereo_path, AUDIO_RATE, np.stack([left, right], axis=1))
print(f"Saved stereo WAV: {stereo_path}")

# =============================================================================
# Diagnostics / Plots
# =============================================================================

print("Generating plots...")

time     = np.arange(len(mpx_hz)) / INPUT_RATE
time_out = np.arange(len(left)) / AUDIO_RATE
n_mpx    = min(5000, len(mpx_hz))
n_out    = min(1000, len(left))

fig, axes = plt.subplots(5, 1, figsize=(14, 14))
fig.suptitle("FM Stereo Decode (bit-exact RTL model)", fontsize=14, fontweight="bold")

# 1. MPX signal
axes[0].plot(time[:n_mpx] * 1e3, mpx_hz[:n_mpx] / 1e3, linewidth=0.7)
axes[0].set_title("FM Demodulated MPX Signal")
axes[0].set_xlabel("Time (ms)")
axes[0].set_ylabel("Deviation (kHz)")
axes[0].grid(True, alpha=0.3)

# 2. MPX spectrum
window = np.hanning(len(mpx_hz))
mag_db = 20 * np.log10(np.abs(np.fft.rfft(mpx_hz * window)) + 1e-12)
mag_db -= mag_db.max()
axes[1].plot(np.fft.rfftfreq(len(mpx_hz), d=1 / INPUT_RATE) / 1e3, mag_db, linewidth=0.8)
axes[1].set_xlim(0, 80)
axes[1].set_ylim(-100, 5)
axes[1].axvline(19, linestyle="--")
axes[1].axvline(38, linestyle="--")
axes[1].set_title("FM Multiplex Spectrum")
axes[1].set_xlabel("Frequency (kHz)")
axes[1].set_ylabel("Magnitude (dBr)")
axes[1].grid(True, alpha=0.3)

# 3. L+R after de-emphasis and the audio low-pass
axes[2].plot(time_out[:n_out] * 1e3, out["s48"][:n_out])
axes[2].set_title("L + R (48 kHz)")
axes[2].set_xlabel("Time (ms)")
axes[2].grid(True, alpha=0.3)

# 4. L-R, mixed down from 38 kHz (half scale until the stereo matrix)
axes[3].plot(time_out[:n_out] * 1e3, out["d48"][:n_out])
axes[3].set_title("L - R (48 kHz, half scale)")
axes[3].set_xlabel("Time (ms)")
axes[3].grid(True, alpha=0.3)

# 5. Stereo output
axes[4].plot(time_out[:n_out] * 1e3, left[:n_out], label="Left", linewidth=0.8)
axes[4].plot(time_out[:n_out] * 1e3, right[:n_out], label="Right", linewidth=0.8, alpha=0.8)
axes[4].set_title("Recovered Stereo Audio")
axes[4].set_xlabel("Time (ms)")
axes[4].legend()
axes[4].grid(True, alpha=0.3)

plt.tight_layout()
plot_path = "./sim_images/fm_stereo_decode.png"
plt.savefig(plot_path, dpi=150)
plt.show()

print(f"Saved: {plot_path}")
print("Done.")
