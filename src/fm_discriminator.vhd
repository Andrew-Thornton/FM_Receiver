-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : FM discriminator
--
-- mpx_o is the phase change from the previous I/Q sample to this one
--
--   mpx[n] = angle(z[n] * conj(z[n-1]))
--
-- which is proportional to the instantaneous frequency, so it is the
-- demodulated FM multiplex (MPX). It is the top MPX_W bits of the CORDIC's
-- phase, a signed fraction of pi: +-2**(MPX_W-1) is +-pi rad per sample.
-- The sample before the first one after reset counts as 0, so the first
-- output is 0.
--
-- The I/Q inputs are widened by one bit before conjugating, so negating the
-- most negative value is exact.
--
-- Averaging the frequency over a sample gives a sinc(f/fs) response, about
-- -0.36 dB at 38 kHz for fs = 240 kHz. stereo_matrix corrects it for L-R.
--
-- Pipeline: complex_mult (2 clocks) then atan2_cordic (ITERATIONS + 2
-- clocks). A new input may arrive every clock.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;

entity fm_discriminator is
  generic(
    INPUT_DATA_W : positive := 16;
    MPX_W        : positive := 18;
    ITERATIONS   : positive := 16
  );
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    real_i : in  signed(INPUT_DATA_W-1 downto 0);
    imag_i : in  signed(INPUT_DATA_W-1 downto 0);
    vld_i  : in  std_logic;
    mpx_o  : out signed(MPX_W-1 downto 0);
    vld_o  : out std_logic
  );
end fm_discriminator;

architecture rtl of fm_discriminator is

  constant WIDE_W  : positive := INPUT_DATA_W + 1;
  constant PROD_W  : positive := 2*WIDE_W + 1;
  constant PHASE_W : positive := 32;

  signal real_wide : signed(WIDE_W-1 downto 0);
  signal imag_wide : signed(WIDE_W-1 downto 0);

  -- conj(z[n-1]), the previous sample with its imaginary part negated
  signal prev_real      : signed(WIDE_W-1 downto 0) := (others => '0');
  signal prev_imag_conj : signed(WIDE_W-1 downto 0) := (others => '0');

  signal prod_real : signed(PROD_W-1 downto 0);
  signal prod_imag : signed(PROD_W-1 downto 0);
  signal prod_vld  : std_logic;

  signal phase     : signed(PHASE_W-1 downto 0);
  signal phase_vld : std_logic;

begin

  real_wide <= resize(real_i, WIDE_W);
  imag_wide <= resize(imag_i, WIDE_W);

  -- Keeps the conjugate of each sample for the next one's product. Reset
  -- clears it, so the first product after reset is 0
  p_previous : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld_i = '1' then
        prev_real      <= real_wide;
        prev_imag_conj <= -imag_wide;
      end if;
      if srst_i = '1' then
        prev_real      <= (others => '0');
        prev_imag_conj <= (others => '0');
      end if;
    end if;
  end process p_previous;

  -- Multiplies each sample by the conjugate of the one before, which rotates
  -- it back by the previous sample's phase
  i_conj_mult : entity vhdl_common.complex_mult
  generic map(
    INPUT_DATA_W => WIDE_W
  )port map(
    clk_i    => clk_i,
    srst_i   => srst_i,
    a_real_i => real_wide,
    a_imag_i => imag_wide,
    b_real_i => prev_real,
    b_imag_i => prev_imag_conj,
    vld_i    => vld_i,
    c_real_o => prod_real,
    c_imag_o => prod_imag,
    vld_o    => prod_vld
  );

  -- Finds the angle of the product, the phase change between the samples
  i_atan2 : entity vhdl_common.atan2_cordic
  generic map(
    ITERATIONS    => ITERATIONS,
    INPUT_DATA_W  => PROD_W,
    OUTPUT_DATA_W => PHASE_W
  )port map(
    clk_i   => clk_i,
    srst_i  => srst_i,
    real_i  => prod_real,
    imag_i  => prod_imag,
    vld_i   => prod_vld,
    phase_o => phase,
    vld_o   => phase_vld
  );

  mpx_o <= phase(PHASE_W-1 downto PHASE_W-MPX_W);
  vld_o <= phase_vld;

end rtl;
