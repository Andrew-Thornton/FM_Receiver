"""
Polyphase Decimation Pipeline for IQ Binary Data
================================================
Input:  raw_data_files/iq_245M.bin
Format: interleaved int16 [real, imag, real, imag, ...]
Rate:   245.76 MHz
Filter: 10 polyphase half-band decimate-by-2 stages (8x FIR3, FIR2, FIR1A)
        = total /1024, bit-exact with src/fm_receiver.vhd (decimation_model.py)
Output: 245.76e6 / 1024 = 240 kHz
"""

import numpy as np
import matplotlib.pyplot as plt
import os
import sys

from decimation_model import decimate_iq, STAGE_FILTERS, DECIMATION

# ─── Configuration ────────────────────────────────────────────────────────────
FILE_PATH   = "raw_data_files/iq_245M.bin"
INPUT_RATE  = 245.76e6          # Hz
OUTPUT_RATE = INPUT_RATE / DECIMATION    # 240 kHz
MAX_SAMPLES = 1e99       # cap the number of IQ samples read, to limit memory

os.makedirs("./sim_images", exist_ok=True)
os.makedirs("./raw_data_files", exist_ok=True)


# ─── Load IQ file ─────────────────────────────────────────────────────────────
if not os.path.exists(FILE_PATH):
    print(f"ERROR: File not found: {FILE_PATH}")
    print("Place iq_245M.bin inside a 'raw_data_files/' directory next to this script.")
    sys.exit(1)

file_bytes = os.path.getsize(FILE_PATH)
max_bytes  = MAX_SAMPLES * 4   # 4 bytes per IQ pair (2× int16)
read_bytes = min(file_bytes, max_bytes)

print(f"File size : {file_bytes/1e6:.1f} MB")
print(f"Reading   : {read_bytes/1e6:.1f} MB  ({read_bytes//4:,} IQ samples)")

raw = np.fromfile(FILE_PATH, dtype=np.int16, count=(read_bytes // 2))
# Deinterleave: even indices = real, odd indices = imag
real_in = raw[0::2]
imag_in = raw[1::2]
print(f"Loaded {len(real_in):,} IQ samples @ {INPUT_RATE/1e6:.2f} MHz")

# ── Signal level diagnostics ──────────────────────────────────────────────────
print(f"  real — max: {np.max(np.abs(real_in))}  median: {np.median(np.abs(real_in))}")
print(f"  imag — max: {np.max(np.abs(imag_in))}  median: {np.median(np.abs(imag_in))}")

# ─── Apply the polyphase decimation chain ─────────────────────────────────────
print(f"Decimating by {DECIMATION} with {len(STAGE_FILTERS)} stages: {', '.join(STAGE_FILTERS)}")
real_out, imag_out = decimate_iq(real_in, imag_in)
signal = real_out.astype(np.float64) + 1j * imag_out.astype(np.float64)

print(f"  real — max: {np.max(np.abs(real_out))}  median: {np.median(np.abs(real_out))}")
print(f"  imag — max: {np.max(np.abs(imag_out))}  median: {np.median(np.abs(imag_out))}")
print(f"\nFinal output: {len(signal):,} samples @ {OUTPUT_RATE/1e3:.3f} kHz")

# ─── Plot ─────────────────────────────────────────────────────────────────────
fig, axes = plt.subplots(3, 1, figsize=(14, 10))
fig.suptitle(
    f"Polyphase Decimation  ×{DECIMATION}  |  {INPUT_RATE/1e6:.2f} MHz  →  {OUTPUT_RATE/1e3:.2f} kHz",
    fontsize=13, fontweight="bold"
)

t = np.arange(len(signal)) / OUTPUT_RATE * 1e3   # time in ms

# — Time-domain: Real ---
ax = axes[0]
ax.plot(t, signal.real, color="#2196F3", linewidth=0.6, label="I (real)")
ax.plot(t, signal.imag, color="#FF9800", linewidth=0.6, alpha=0.75, label="Q (imag)")
ax.set_xlabel("Time (ms)")
ax.set_ylabel("Amplitude (counts)")
ax.set_title("Time Domain — I/Q after polyphase decimation")
ax.legend(loc="upper right")
ax.grid(True, alpha=0.3)

# — Power Spectrum (Welch) ---
from scipy.signal import welch
nperseg = min(1024, len(signal) // 4)
freq_r, psd_r = welch(signal.real, fs=OUTPUT_RATE, nperseg=nperseg)
freq_i, psd_i = welch(signal.imag, fs=OUTPUT_RATE, nperseg=nperseg)
freq_khz = freq_r / 1e3

ax = axes[1]
ax.semilogy(freq_khz, psd_r, color="#2196F3", linewidth=0.9, label="I PSD")
ax.semilogy(freq_khz, psd_i, color="#FF9800", linewidth=0.9, alpha=0.8, label="Q PSD")
ax.set_xlabel("Frequency (kHz)")
ax.set_ylabel("PSD (counts²/Hz)")
ax.set_title("Power Spectral Density (Welch)")
ax.legend(loc="upper right")
ax.grid(True, which="both", alpha=0.3)

# — Complex spectrum (FFT) ---
N = len(signal)
window = np.hanning(N)
spectrum = np.fft.fftshift(np.fft.fft(signal * window))
freqs    = np.fft.fftshift(np.fft.fftfreq(N, d=1/OUTPUT_RATE)) / 1e3
mag_db   = 20 * np.log10(np.abs(spectrum) / N + 1e-12)

ax = axes[2]
ax.plot(freqs, mag_db, color="#4CAF50", linewidth=0.6)
ax.set_xlabel("Frequency (kHz)")
ax.set_ylabel("Magnitude (dBFS)")
ax.set_title("Complex FFT Spectrum")
ax.set_ylim(bottom=mag_db.max() - 80)
ax.grid(True, alpha=0.3)

plt.tight_layout()
out_path = "./sim_images/decimation_output.png"
plt.savefig(out_path, dpi=150, bbox_inches="tight")
print(f"\nPlot saved → {out_path}")

# ─── Save output as interleaved int16 binary ──────────────────────────────────
rate_khz = int(OUTPUT_RATE / 1e3)
out_path = f"./raw_data_files/decimated_data_{rate_khz}kHz.bin"

interleaved = np.empty(len(signal) * 2, dtype=np.int16)
interleaved[0::2] = real_out.astype(np.int16)
interleaved[1::2] = imag_out.astype(np.int16)
interleaved.tofile(out_path)

# Print first 10 int16 values in hex
print("First 10 input words (int16, hex):")
for i, val in enumerate(interleaved[:10]):
    print(f"size of interleaved = {sys.getsizeof(val)}")
    print(f"  [{i}] 0x{int(val) & 0xFFFF:04X}  ({val})")

print(f"\nSaved {len(signal):,} IQ pairs → {out_path}")
print(f"Format : interleaved int16 [I, Q, I, Q, ...]")
print(f"Size   : {os.path.getsize(out_path):,} bytes")

plt.show()