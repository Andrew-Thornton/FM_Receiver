-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : Stereo matrix, L+R and L-R to left and right
--
--   d_corr  = (d * DROOP_GAIN) >> DROOP_BITS
--   left_o  = saturate((s + d_corr) >> OUTPUT_SHIFT)
--   right_o = saturate((s - d_corr) >> OUTPUT_SHIFT)
--
-- DROOP_GAIN / 2**DROOP_BITS restores the x2 the mixer leaves out and
-- corrects the discriminator's ~4% droop at 38 kHz, so L-R matches L+R and
-- the channels separate. See py_sim/design_demod_filters.py.
--
-- Two clocks of latency, a new input may arrive every clock.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.all;

entity stereo_matrix is
  generic(
    DATA_W       : positive := 18;
    OUTPUT_W     : positive := 16;
    DROOP_GAIN   : natural  := 34159;
    DROOP_BITS   : natural  := 14;
    OUTPUT_SHIFT : natural  := 2
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    s_i     : in  signed(DATA_W-1 downto 0);
    d_i     : in  signed(DATA_W-1 downto 0);
    vld_i   : in  std_logic;
    left_o  : out signed(OUTPUT_W-1 downto 0);
    right_o : out signed(OUTPUT_W-1 downto 0);
    vld_o   : out std_logic
  );
end stereo_matrix;

architecture rtl of stereo_matrix is

  constant GAIN_W : positive := ceil_log2(DROOP_GAIN + 1) + 1;
  constant PROD_W : positive := DATA_W + GAIN_W;
  constant SUM_W  : positive := PROD_W - DROOP_BITS + 1;

  -- clamps to OUTPUT_W bits
  function saturate(x : signed) return signed is
    constant MAX : signed(OUTPUT_W-1 downto 0) := ('0', others => '1');
    constant MIN : signed(OUTPUT_W-1 downto 0) := ('1', others => '0');
  begin
    if x > MAX then
      return MAX;
    elsif x < MIN then
      return MIN;
    end if;
    return resize(x, OUTPUT_W);
  end function saturate;

  signal d_prod : signed(PROD_W-1 downto 0) := (others => '0');
  signal s_r    : signed(DATA_W-1 downto 0) := (others => '0');
  signal vld1   : std_logic := '0';

  signal left_r  : signed(OUTPUT_W-1 downto 0) := (others => '0');
  signal right_r : signed(OUTPUT_W-1 downto 0) := (others => '0');
  signal vld2    : std_logic := '0';

begin

  -- Scales L-R by the droop correction, holding L+R alongside it
  p_droop : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld_i = '1' then
        d_prod <= d_i * to_signed(DROOP_GAIN, GAIN_W);
        s_r    <= s_i;
      end if;
      vld1 <= vld_i;
      if srst_i = '1' then
        vld1 <= '0';
      end if;
    end if;
  end process p_droop;

  -- Forms left = (L+R) + (L-R) and right = (L+R) - (L-R), scaled and
  -- saturated to the output width
  p_matrix : process(clk_i)
    variable d_corr : signed(SUM_W-1 downto 0);
  begin
    if rising_edge(clk_i) then
      if vld1 = '1' then
        d_corr  := resize(shift_right(d_prod, DROOP_BITS), SUM_W);
        left_r  <= saturate(shift_right(resize(s_r, SUM_W) + d_corr, OUTPUT_SHIFT));
        right_r <= saturate(shift_right(resize(s_r, SUM_W) - d_corr, OUTPUT_SHIFT));
      end if;
      vld2 <= vld1;
      if srst_i = '1' then
        vld2 <= '0';
      end if;
    end if;
  end process p_matrix;

  left_o  <= left_r;
  right_o <= right_r;
  vld_o   <= vld2;

end rtl;
