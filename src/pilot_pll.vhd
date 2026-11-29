-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : 19 kHz pilot PLL, giving the 38 kHz stereo subcarrier
--
-- An NCO phase theta (32 bits, 2**32 = 2 pi) locks to the pilot's sine,
-- sin(w t + p), and sub_o is sin(2 theta), the subcarrier ITU-R BS.450 puts
-- the L-R signal on. mpx_o is the input sample, delayed to line up with it.
--
-- For each sample
--   cos   = SIN_LUT(theta + pi/2)          sub = SIN_LUT(2 theta)
--   pd    = mpx * cos                      phase detector, ~ sin(p - theta)
--   lp    = lp + (pd - lp) >> LPF_SHIFT    one-pole low-pass on the detector
--   integ = integ + lp
--   theta = theta + FREQ_WORD + (lp >> KP_SHIFT) + (integ >> KI_SHIFT)
-- using the theta from before the update for this sample's outputs. The
-- table index is the top SIN_LUT_BITS of theta, or of 2 theta.
--
-- Without a pilot the NCO runs at FREQ_WORD, and the L-R path mixes the mono
-- audio up to 23-53 kHz, where the audio low-pass removes it.
--
-- Pipeline, per sample
--   clock 0 : table lookups for theta
--   clock 1 : phase detector product, mpx_o / sub_o / vld_o registered
--   clock 2 : low-pass
--   clock 3 : integrator
--   clock 4 : NCO update
-- so inputs must be at least 5 clocks apart.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

library vhdl_common;
use vhdl_common.common_types_pkg.all;

entity pilot_pll is
  generic(
    MPX_W        : positive := 18;
    FREQ_WORD    : natural  := 340018244;
    LPF_SHIFT    : positive := 6;
    KP_SHIFT     : natural  := 7;
    KI_SHIFT     : natural  := 18;
    SIN_LUT_BITS : positive := 12;
    SIN_LUT_W    : positive := 16
  );
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    mpx_i  : in  signed(MPX_W-1 downto 0);
    vld_i  : in  std_logic;
    mpx_o  : out signed(MPX_W-1 downto 0);
    sub_o  : out signed(SIN_LUT_W-1 downto 0);
    vld_o  : out std_logic
  );
end pilot_pll;

architecture rtl of pilot_pll is

  constant LUT_SIZE : positive := 2**SIN_LUT_BITS;
  constant PD_W     : positive := MPX_W + SIN_LUT_W;
  constant INTEG_W  : positive := 48;

  -- round((2**(SIN_LUT_W-1) - 1) * sin(2 pi k / LUT_SIZE)), a full sine wave
  function make_sin_lut return array_signed_t is
    constant AMPLITUDE : real := real(2**(SIN_LUT_W-1) - 1);
    variable lut : array_signed_t(0 to LUT_SIZE-1)(SIN_LUT_W-1 downto 0);
  begin
    for k in 0 to LUT_SIZE-1 loop
      lut(k) := to_signed(integer(round(AMPLITUDE * sin(MATH_2_PI * real(k) / real(LUT_SIZE)))), SIN_LUT_W);
    end loop;
    return lut;
  end function make_sin_lut;

  constant SIN_LUT : array_signed_t(0 to LUT_SIZE-1)(SIN_LUT_W-1 downto 0) := make_sin_lut;

  signal theta : unsigned(31 downto 0) := (others => '0');

  -- clock 0, table lookups
  signal mpx_r  : signed(MPX_W-1 downto 0) := (others => '0');
  signal cos_r  : signed(SIN_LUT_W-1 downto 0) := (others => '0');
  signal sub_r  : signed(SIN_LUT_W-1 downto 0) := (others => '0');
  signal s1_vld : std_logic := '0';

  -- clock 1, phase detector and outputs
  signal pd      : signed(PD_W-1 downto 0) := (others => '0');
  signal mpx_out : signed(MPX_W-1 downto 0) := (others => '0');
  signal sub_out : signed(SIN_LUT_W-1 downto 0) := (others => '0');
  signal s2_vld  : std_logic := '0';

  -- clocks 2 and 3, loop filter
  signal lp     : signed(PD_W-1 downto 0) := (others => '0');
  signal s3_vld : std_logic := '0';
  signal integ  : signed(INTEG_W-1 downto 0) := (others => '0');
  signal s4_vld : std_logic := '0';

begin

  -- Looks up cos(theta) for the phase detector and sin(2 theta) for the
  -- subcarrier, from the top bits of theta and of 2 theta
  p_lookup : process(clk_i)
    variable index     : unsigned(SIN_LUT_BITS-1 downto 0);
    variable cos_index : unsigned(SIN_LUT_BITS-1 downto 0);
  begin
    if rising_edge(clk_i) then
      index     := theta(31 downto 32-SIN_LUT_BITS);
      cos_index := index + to_unsigned(LUT_SIZE/4, SIN_LUT_BITS);
      if vld_i = '1' then
        mpx_r <= mpx_i;
        cos_r <= SIN_LUT(to_integer(cos_index));
        sub_r <= SIN_LUT(to_integer(theta(30 downto 31-SIN_LUT_BITS)));
      end if;
      s1_vld <= vld_i;

      assert srst_i = '1' or vld_i /= '1' or (s1_vld = '0' and s2_vld = '0' and s3_vld = '0' and s4_vld = '0')
        report "pilot_pll: vld_i arrived before the previous sample updated the NCO, " &
               "inputs must be at least 5 clocks apart"
        severity error;

      if srst_i = '1' then
        s1_vld <= '0';
      end if;
    end if;
  end process p_lookup;

  -- Multiplies the MPX by cos(theta): the pilot term averages to
  -- sin(pilot phase - theta), and registers the outputs
  p_detect : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if s1_vld = '1' then
        pd      <= mpx_r * cos_r;
        mpx_out <= mpx_r;
        sub_out <= sub_r;
      end if;
      s2_vld <= s1_vld;
      if srst_i = '1' then
        s2_vld <= '0';
      end if;
    end if;
  end process p_detect;

  -- One-pole low-pass on the phase detector, removing most of the audio and
  -- the 38 kHz term before the loop filter
  p_loop_lpf : process(clk_i)
    variable diff : signed(PD_W downto 0);
  begin
    if rising_edge(clk_i) then
      if s2_vld = '1' then
        diff := resize(pd, PD_W+1) - resize(lp, PD_W+1);
        lp   <= lp + resize(shift_right(diff, LPF_SHIFT), PD_W);
      end if;
      s3_vld <= s2_vld;
      if srst_i = '1' then
        lp     <= (others => '0');
        s3_vld <= '0';
      end if;
    end if;
  end process p_loop_lpf;

  -- Integral path of the PI loop filter
  p_integrate : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if s3_vld = '1' then
        integ <= integ + resize(lp, INTEG_W);
      end if;
      s4_vld <= s3_vld;
      if srst_i = '1' then
        integ  <= (others => '0');
        s4_vld <= '0';
      end if;
    end if;
  end process p_integrate;

  -- Advances the NCO by the nominal pilot frequency plus the proportional
  -- and integral corrections, wrapping at 2 pi
  p_nco : process(clk_i)
    variable adjust : signed(31 downto 0);
  begin
    if rising_edge(clk_i) then
      if s4_vld = '1' then
        adjust := resize(shift_right(lp, KP_SHIFT), 32) + resize(shift_right(integ, KI_SHIFT), 32);
        theta  <= theta + to_unsigned(FREQ_WORD, 32) + unsigned(adjust);
      end if;
      if srst_i = '1' then
        theta <= (others => '0');
      end if;
    end if;
  end process p_nco;

  mpx_o <= mpx_out;
  sub_o <= sub_out;
  vld_o <= s2_vld;

end rtl;
