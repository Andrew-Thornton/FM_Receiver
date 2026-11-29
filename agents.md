# FM_Receiver project
A for-fun FM broadcast receiver built on an unused RF-ADC channel of a ZCU208 (RFSoC Gen 3, XCZU48DR).
Target station: Triple J, 105.5 MHz.

## Signal chain (target)
| Stage | Where | Output rate | Notes |
|---|---|---|---|
| RF-ADC | RFDC | 4.9152 GSPS real | Deliberately overkill |
| NCO mix + ÷20 decimator | RFDC | 245.76 MSPS complex | NCO = 105.5 MHz. 16-bit I + 16-bit Q, one sample per clock |
| 10 × ÷2 polyphase decimator | `sub/VHDL_Common/src/dsp/polyphase_decimator_symmetrical.vhd` | 240 kSPS complex | 8× FIR3, then FIR2, then FIR1A. Also acts as the channel filter |
| FM discriminator | `src/fm_demodulate.vhd` | 240 kSPS real (MPX) | Multiply by previous sample's conjugate, then `atan2_cordic` |
| Mono (L+R) extraction | fabric | 48 kSPS (240 kHz ÷ 5) | 15 kHz low-pass, 50 µs de-emphasis (Australia) |
| Capture | BRAM ILA | | First hardware milestone |

Rate and bandwidth checks:
- 245.76 MHz ÷ 240 kHz = 1024 = 2¹⁰, so there are 10 decimate-by-2 stages.
- The decimation chain's response is flat (−0.01 dB) to ±100 kHz, −3 dB at ±116 kHz, and −97 dB at ±200 kHz, where the adjacent channel sits.
- This is deliberately narrower than Carson bandwidth: 2(75 + 53) = 256 kHz for stereo, or 2(75 + 99) = 348 kHz with a conservative 99 kHz top frequency. A floating-point simulation of the cost:
  - Worst case (full-scale 15 kHz in L only): the distortion added sits 69 dB below the signal in the mono band (0–15 kHz) and 40 dB below in the L−R band (23–53 kHz).
  - Typical content (L = 1 kHz, R = 6 kHz): 104 dB and 66 dB.
- Why not 480 kSPS: that chain is flat to ±200 kHz, so a station 200 kHz away reaches the discriminator unattenuated. With a neighbour at −10 dB, mono quality fell to about 45–50 dB and L−R to about 29 dB. 480 kSPS would also need a separate channel filter. Don't move to 480 kSPS unless asked.
- ±75 kHz deviation at 240 kSPS is ±2π·75/240 ≈ ±1.96 rad of phase change per sample, below the ±π wrap point. Size the discriminator output for this.
- The conjugate-multiply discriminator has a sinc(f/fs) response: −0.71 dB at 53 kHz. Left uncorrected, this lowers L−R by about 4% and limits stereo separation to about 34 dB. The stereo stage must correct it, either with a gain of about 1.04 on L−R before the stereo matrix or with a small compensation filter.

## Current state vs target
- Done: `src/fm_receiver.vhd` decimates with the 10-stage polyphase chain to 240 kHz and feeds `fm_demodulate`. The 240 kSPS I/Q is also brought out on `dec_real_o` / `dec_imag_o` / `dec_vld_o` for checking and ILA capture.
- Done: `py_sim/decimation_model.py` is the bit-exact model of that chain. `py_sim/decimate.py` uses it, and `tb/fm_receiver_tb` checks the RTL against it.
- Next: `src/fm_demodulate.vhd` (milestone 3) is unfinished. Its outputs aren't driven yet, and it doesn't follow the style rules yet. `py_sim/demodulate.py` and `tb/fm_demodulate_tb` expect 240 kHz input.
- Where the code and this file disagree, this file describes the target. Point out the disagreement rather than silently picking one.

## Milestones
1. Python model of the full chain at 240 kHz (generate → decimate → demodulate).
2. Polyphase decimation chain in `src/fm_receiver.vhd`, checked against the Python model. (Done.)
3. FM discriminator at 240 kSPS.
4. Mono (L+R) extraction, captured in a BRAM ILA on hardware.
5. Later: stereo (19 kHz pilot, 38 kHz L−R subcarrier, discriminator droop correction on L−R), then audio out to a speaker.

Work on the current milestone. Don't start later ones unless asked.

## Hardware constraints
- One clock domain: 245.76 MHz on `clk_i`. Reset is `srst_i`, synchronous, active high.
- Each stage uses `polyphase_decimator_symmetrical`, which skips the half-band's zero taps and shares one product between mirrored taps. The whole chain needs 26 multipliers, against 42 for `polyphase_decimator`, and gives identical outputs. It only accepts symmetric coefficients, which all the PG269 sets are.
- The decimator filters one real stream, so each stage needs one instance for I and one for Q.
- Decimator stage n (from 0) receives one input every 2ⁿ clocks. Set `CLOCKS_PER_INPUT => 2**n` so later stages share multipliers.

## Fixed point
- Default: 16-bit I and Q between decimator stages, with `SHIFT_RIGHT_BITS => RFSOC_<FIR>_GAIN_BITS` for unity DC gain (from `fir_filter_pkg`).
- Outputs truncate, as `polyphase_decimator_symmetrical` does today. Over 10 stages this leaves a DC offset of about −5 LSB on both I and Q, as measured by `tb/fm_receiver_tb`. Rounding in the decimator would remove it; that change belongs in VHDL_Common.
- Headroom: FIR3's worst-case gain is 1.254, so an input above ±26131 can overflow stage 0, though only for a signal lined up against the coefficients. The RTL would wrap; `decimation_model.py` raises `OverflowError` instead.
- Any change to bit widths, rounding or saturation must be made in the HDL and the Python model together.

## Python model (py_sim)
`py_sim` is the reference model for the firmware. Each HDL block should have a matching Python function with the same fixed-point behaviour.
- Decimation must match the HDL bit for bit.
- Demodulation may match within a tolerance (the CORDIC is approximate). State the tolerance in the testbench.

Run the scripts from inside `py_sim/`, because their paths are relative:
- `wav_shortener.py`: `input_files/my_wav.wav` → `input_files/my_wav_short.wav` (1 s clip).
- `generate_fm_signal.py`: `input_files/my_wav_short.wav` → `raw_data_files/iq_245M.bin`, an FM signal representative of a real-world broadcast at 245.76 MSPS complex. Also writes a noisy version, `iq_245M_noisy.bin`.
  - Follows ITU-R BS.450: the 19 kHz pilot and the 38 kHz subcarrier are both sines, in phase. Uses 50 µs pre-emphasis, a fixed 10% pilot, and audio peaking at 90% of ±75 kHz.
  - Options at the top of the FM section: `CARRIER_OFFSET_HZ` (tuning error) and `NEIGHBOUR_LEVEL_DB` / `NEIGHBOUR_OFFSET_HZ` (an adjacent station). Both are off by default.
- `decimate.py`: `raw_data_files/iq_245M.bin` → `raw_data_files/decimated_data_240kHz.bin`.
- `demodulate.py`: the decimated file → mono and stereo audio in `output_files/mono_out.wav` and `output_files/stereo_out.wav`.

All `.bin` files are interleaved int16 `[I, Q, I, Q, ...]`.

## VHDL style
Shared style rules match `sub/VHDL_Common/agents.md`.
- VHDL-2008. Shared modules come from library `vhdl_common` (`sub/VHDL_Common`).
- Every file starts with this header:
  ```
  -------------------------------------------------------------------------------
  -- Author        : Andrew Thornton
  -- Standard      : VHDL 2008
  -------------------------------------------------------------------------------
  -- Description   : <what this module does>
  -------------------------------------------------------------------------------
  ```
- Ports: `_i` for inputs, `_o` for outputs. Clock `clk_i`, reset `srst_i`, valid `vld_i` / `vld_o`.
- Generics and constants are UPPER_CASE. Types end in `_t`. Generate labels end in `_g`. Delayed copies of a signal end in `_z`, `_zz`, `_zzz`.
- Every process is named with a `p_` prefix, for example `p_accumulate`.
- Instance labels use a `u_` prefix, for example `u_atan2`, so they don't look like `_i` inputs. Existing code uses an `_i` suffix; don't rename it unless asked.
- Put a comment above every process and every instantiation describing what it does.

## Testing
- Use the latest NVC simulator with cocotb. Testbenches live in `tb/<module>_tb/`.
- Every module that is not a package has a cocotb testbench that checks its output against the Python model with assertions, not just waveforms.
- Each testbench includes a short test marked `@pytest.mark.prod`. It uses synthetic stimulus (tones, chirps, noise), needs no files outside git, and runs in about a minute or less. Run these with `pytest -n auto -m prod`.
- Long, file-driven runs are for local use only. One second of audio is about 245 million clocks at the decimator input.
- CI is not set up yet.

## Repo rules
- Never commit `.wav`, `.bin` or generated `.png` files (all are in `.gitignore`). Input songs are copyrighted.
- `sub/VHDL_Common` is a git submodule. Make and commit changes to shared modules in the VHDL_Common repo first, then update the submodule pointer here. Follow `sub/VHDL_Common/agents.md` for work inside it.
- Setup: `git submodule update --init --recursive`, `python setup_venv.py`, then `source .venv/bin/activate`.
