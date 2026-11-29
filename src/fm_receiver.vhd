-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : FM broadcast receiver top level
--
-- The RFDC has already mixed the station to 0 Hz with its NCO and decimated
-- by 20, so this receives 245.76 MSPS complex baseband, one 16 bit I/Q
-- sample per clock. Ten polyphase half-band stages decimate it by 1024 to
-- 240 kSPS:
--
--   stages 0-7 : FIR3   (245.76 MHz -> 960 kHz)
--   stage  8   : FIR2   (960 kHz    -> 480 kHz)
--   stage  9   : FIR1A  (480 kHz    -> 240 kHz)
--
-- Each stage is a polyphase_decimator_symmetrical, which skips the half-band's
-- zero taps and shares one product between mirrored taps. Stage n receives
-- one input every 2**n clocks, so it shares its multipliers over
-- CLOCKS_PER_INPUT = 2**n clocks. Every stage has unity DC gain and keeps the
-- 16 bit data width. The chain is also the channel filter: flat to
-- +-100 kHz, -3 dB at +-116 kHz and -97 dB at +-200 kHz.
--
-- The 240 kSPS I/Q is brought out on dec_real_o / dec_imag_o / dec_vld_o, for
-- checking against py_sim/decimation_model.py and for ILA capture, and feeds
-- the FM demodulator. Its 48 kSPS left/right come out on left_o / right_o /
-- b_vld_o, and as I2S on i2s_bclk_o / i2s_lrclk_o / i2s_data_o for a pair of
-- MAX98357A amplifiers.
--
-- I2S: bclk = 245.76 MHz / 80 = 3.072 MHz, 64 bclk per 48 kHz frame, so the
-- demodulator's one pair every 5120 clocks fills exactly one frame. The
-- first 100 ms after reset are sent as silence, while the pilot PLL locks
-- and the filters fill.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.ceil_log2;
use vhdl_common.common_types_pkg.all;
use vhdl_common.fir_filter_pkg.all;

library work;
use work.fm_demod_pkg.DEMOD_SAMPLE_RATE_HZ;
use work.fm_demod_pkg.AUDIO_DECIMATION;

entity fm_receiver is
  generic(
    INPUT_CLK_FREQ_HZ : positive := 245760000;
    INPUT_DATA_W      : positive := 16;
    OUTPUT_DATA_W     : positive := 16
  );
  port(
    clk_i       : in  std_logic;
    srst_i      : in  std_logic;
    real_i      : in  signed(INPUT_DATA_W-1 downto 0);
    imag_i      : in  signed(INPUT_DATA_W-1 downto 0);
    vld_i       : in  std_logic := '1';
    dec_real_o  : out signed(INPUT_DATA_W-1 downto 0);
    dec_imag_o  : out signed(INPUT_DATA_W-1 downto 0);
    dec_vld_o   : out std_logic;
    left_o      : out signed(OUTPUT_DATA_W-1 downto 0);
    right_o     : out signed(OUTPUT_DATA_W-1 downto 0);
    b_vld_o     : out std_logic;
    i2s_bclk_o  : out std_logic;
    i2s_lrclk_o : out std_logic;
    i2s_data_o  : out std_logic
  );
end fm_receiver;

architecture rtl of fm_receiver is

  constant DESIRED_OUTPUT_FREQ_HZ : positive := 240000;
  constant DIVISION_REQUIRED      : positive := INPUT_CLK_FREQ_HZ/DESIRED_OUTPUT_FREQ_HZ;
  constant NUM_STAGES             : natural  := ceil_log2(DIVISION_REQUIRED);

  -- I2S to the amplifiers: 32 bit slots, so 64 bclk per 48 kHz frame
  constant AUDIO_RATE_HZ     : positive := DEMOD_SAMPLE_RATE_HZ / AUDIO_DECIMATION;
  constant I2S_SLOT_W        : positive := 32;
  constant I2S_BCLK_DIV      : positive := INPUT_CLK_FREQ_HZ / (AUDIO_RATE_HZ * 2 * I2S_SLOT_W);
  constant AUDIO_MUTE_FRAMES : natural  := AUDIO_RATE_HZ / 10;

  -- PG269 half-band coefficient sets in fir_filter_pkg
  type half_band_t is (HB_FIR1A, HB_FIR2, HB_FIR3);

  -- FIR3 for the early stages, FIR2 next to last, and the sharpest, FIR1A,
  -- last, as the RFDC's own decimation chain does
  function stage_filter(stage : natural) return half_band_t is
  begin
    if stage = NUM_STAGES-1 then
      return HB_FIR1A;
    elsif stage = NUM_STAGES-2 then
      return HB_FIR2;
    end if;
    return HB_FIR3;
  end function stage_filter;

  function filter_taps(hb : half_band_t) return positive is
  begin
    case hb is
      when HB_FIR1A => return RFSOC_FIR1A_TAPS;
      when HB_FIR2  => return RFSOC_FIR2_TAPS;
      when HB_FIR3  => return RFSOC_FIR3_TAPS;
    end case;
  end function filter_taps;

  function filter_coef_bits(hb : half_band_t) return positive is
  begin
    case hb is
      when HB_FIR1A => return RFSOC_FIR1A_COEF_BITS;
      when HB_FIR2  => return RFSOC_FIR2_COEF_BITS;
      when HB_FIR3  => return RFSOC_FIR3_COEF_BITS;
    end case;
  end function filter_coef_bits;

  function filter_coefficients(hb : half_band_t) return array_signed_t is
  begin
    case hb is
      when HB_FIR1A => return RFSOC_FIR1A_COEF;
      when HB_FIR2  => return RFSOC_FIR2_COEF;
      when HB_FIR3  => return RFSOC_FIR3_COEF;
    end case;
  end function filter_coefficients;

  -- shifting right by GAIN_BITS gives each set unity DC gain
  function filter_gain_bits(hb : half_band_t) return natural is
  begin
    case hb is
      when HB_FIR1A => return RFSOC_FIR1A_GAIN_BITS;
      when HB_FIR2  => return RFSOC_FIR2_GAIN_BITS;
      when HB_FIR3  => return RFSOC_FIR3_GAIN_BITS;
    end case;
  end function filter_gain_bits;

  -- I and Q at the input of each stage, index NUM_STAGES is the chain output
  signal real_stage : array_signed_t(0 to NUM_STAGES)(INPUT_DATA_W-1 downto 0) := (others => (others => '0'));
  signal imag_stage : array_signed_t(0 to NUM_STAGES)(INPUT_DATA_W-1 downto 0) := (others => (others => '0'));
  signal stage_vld  : std_logic_vector(0 to NUM_STAGES) := (others => '0');

  -- 48 kSPS audio from the demodulator
  signal audio_left  : signed(OUTPUT_DATA_W-1 downto 0);
  signal audio_right : signed(OUTPUT_DATA_W-1 downto 0);
  signal audio_vld   : std_logic;

begin

  assert INPUT_CLK_FREQ_HZ = 245760000
  report "fm_receiver: the decimation plan assumes a 245.76 MHz input sample rate"
  severity failure;

  assert INPUT_CLK_FREQ_HZ mod DESIRED_OUTPUT_FREQ_HZ = 0 and 2**NUM_STAGES = DIVISION_REQUIRED
  report "fm_receiver: the input rate must be a power of 2 times 240 kHz"
  severity failure;

  assert NUM_STAGES >= 2
  report "fm_receiver: the chain needs at least the FIR2 and FIR1A stages"
  severity failure;

  assert I2S_BCLK_DIV * AUDIO_RATE_HZ * 2 * I2S_SLOT_W = INPUT_CLK_FREQ_HZ
  report "fm_receiver: an I2S frame must be a whole number of clocks"
  severity failure;

  real_stage(0) <= real_i;
  imag_stage(0) <= imag_i;
  stage_vld(0)  <= vld_i;

  -- Ten decimate-by-2 stages, each with one polyphase_decimator_symmetrical
  -- for I and one for Q, using that stage's half-band coefficients
  decimation_stage_g : for stage in 0 to NUM_STAGES-1 generate
    constant HALF_BAND        : half_band_t := stage_filter(stage);
    constant TAPS             : positive    := filter_taps(HALF_BAND);
    constant COEFFICIENT_BITS : positive    := filter_coef_bits(HALF_BAND);
    constant COEFFICIENTS     : array_signed_t(0 to TAPS-1)(COEFFICIENT_BITS-1 downto 0) := filter_coefficients(HALF_BAND);
    constant SHIFT_RIGHT_BITS : natural     := filter_gain_bits(HALF_BAND);
  begin

    -- Decimates I by 2. Its input arrives at most once every 2**stage
    -- clocks, so the multipliers are shared over that many clocks
    i_dec_real : entity vhdl_common.polyphase_decimator_symmetrical
    generic map(
      TAPS              => TAPS,
      COEFFICIENT_BITS  => COEFFICIENT_BITS,
      COEFFICIENTS      => COEFFICIENTS,
      CLOCKS_PER_INPUT  => 2**stage,
      INPUT_DATA_WIDTH  => INPUT_DATA_W,
      OUTPUT_DATA_WIDTH => INPUT_DATA_W,
      SHIFT_RIGHT_BITS  => SHIFT_RIGHT_BITS
    )port map(
      clk_i  => clk_i,
      srst_i => srst_i,
      data_i => real_stage(stage),
      vld_i  => stage_vld(stage),
      data_o => real_stage(stage+1),
      vld_o  => stage_vld(stage+1)
    );

    -- Decimates Q by 2 identically. It sees the same valids as I, so its
    -- vld_o matches the I decimator's and is left open
    i_dec_imag : entity vhdl_common.polyphase_decimator_symmetrical
    generic map(
      TAPS              => TAPS,
      COEFFICIENT_BITS  => COEFFICIENT_BITS,
      COEFFICIENTS      => COEFFICIENTS,
      CLOCKS_PER_INPUT  => 2**stage,
      INPUT_DATA_WIDTH  => INPUT_DATA_W,
      OUTPUT_DATA_WIDTH => INPUT_DATA_W,
      SHIFT_RIGHT_BITS  => SHIFT_RIGHT_BITS
    )port map(
      clk_i  => clk_i,
      srst_i => srst_i,
      data_i => imag_stage(stage),
      vld_i  => stage_vld(stage),
      data_o => imag_stage(stage+1),
      vld_o  => open
    );

  end generate decimation_stage_g;

  dec_real_o <= real_stage(NUM_STAGES);
  dec_imag_o <= imag_stage(NUM_STAGES);
  dec_vld_o  <= stage_vld(NUM_STAGES);

  -- FM demodulator, fed the 240 kSPS I/Q from the last decimation stage
  i_fm_demodulate : entity work.fm_demodulate
  generic map(
    INPUT_CLK_FREQ_HZ => INPUT_CLK_FREQ_HZ,
    INPUT_DATA_W      => INPUT_DATA_W,
    OUTPUT_DATA_W     => OUTPUT_DATA_W
  )port map(
    clk_i   => clk_i,
    srst_i  => srst_i,
    real_i  => real_stage(NUM_STAGES),
    imag_i  => imag_stage(NUM_STAGES),
    vld_i   => stage_vld(NUM_STAGES),
    left_o  => audio_left,
    right_o => audio_right,
    b_vld_o => audio_vld
  );

  left_o  <= audio_left;
  right_o <= audio_right;
  b_vld_o <= audio_vld;

  -- Sends the left/right audio as I2S to the two MAX98357A amplifiers,
  -- silent for the first 100 ms after reset
  i_i2s : entity work.i2s_transmitter
  generic map(
    DATA_W      => OUTPUT_DATA_W,
    SLOT_W      => I2S_SLOT_W,
    BCLK_DIV    => I2S_BCLK_DIV,
    MUTE_FRAMES => AUDIO_MUTE_FRAMES
  )port map(
    clk_i   => clk_i,
    srst_i  => srst_i,
    left_i  => audio_left,
    right_i => audio_right,
    vld_i   => audio_vld,
    bclk_o  => i2s_bclk_o,
    lrclk_o => i2s_lrclk_o,
    data_o  => i2s_data_o
  );

end rtl;
