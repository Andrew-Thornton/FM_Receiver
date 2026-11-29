-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : De-emphasis, a one-pole low-pass
--
--   y[n] = y[n-1] + alpha * (x[n] - y[n-1])
--
-- with alpha = ALPHA / 2**ALPHA_BITS. For a time constant tau at sample rate
-- fs, alpha = 1 - exp(-1/(fs*tau)) matches the analogue 1/(1 + s*tau). At
-- 240 kHz that is within 0.06 dB of it up to 15 kHz; at 48 kHz it would be
-- 1.4 dB out, which is why the demodulator de-emphasises before decimating.
--
-- y keeps FRAC_BITS extra LSBs, so small steps are not lost to truncation.
-- data_o is y without them (a floor shift). y starts at 0 after reset.
--
-- Pipeline, per sample
--   clock 0 : x - y
--   clock 1 : * alpha
--   clock 2 : y updated, data_o / vld_o
-- so inputs must be at least 3 clocks apart.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity deemphasis_filter is
  generic(
    DATA_W     : positive := 18;
    ALPHA      : natural  := 20960;
    ALPHA_BITS : positive := 18;
    FRAC_BITS  : natural  := 8
  );
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    data_i : in  signed(DATA_W-1 downto 0);
    vld_i  : in  std_logic;
    data_o : out signed(DATA_W-1 downto 0);
    vld_o  : out std_logic
  );
end deemphasis_filter;

architecture rtl of deemphasis_filter is

  constant ACC_W   : positive := DATA_W + FRAC_BITS;
  constant DIFF_W  : positive := ACC_W + 1;
  constant ALPHA_S : signed(ALPHA_BITS downto 0) := to_signed(ALPHA, ALPHA_BITS+1);

  signal acc  : signed(ACC_W-1 downto 0) := (others => '0');
  signal diff : signed(DIFF_W-1 downto 0) := (others => '0');
  signal step : signed(DIFF_W+ALPHA_BITS downto 0) := (others => '0');
  signal vld1 : std_logic := '0';
  signal vld2 : std_logic := '0';
  signal vld3 : std_logic := '0';

begin

  -- Forms x - y, with x scaled up to y's fractional LSBs
  p_difference : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld_i = '1' then
        diff <= shift_left(resize(data_i, DIFF_W), FRAC_BITS) - resize(acc, DIFF_W);
      end if;
      vld1 <= vld_i;

      assert srst_i = '1' or vld_i /= '1' or (vld1 = '0' and vld2 = '0')
        report "deemphasis_filter: vld_i arrived before the previous sample updated y, " &
               "inputs must be at least 3 clocks apart"
        severity error;

      if srst_i = '1' then
        vld1 <= '0';
      end if;
    end if;
  end process p_difference;

  -- Scales the difference by alpha
  p_scale : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld1 = '1' then
        step <= diff * ALPHA_S;
      end if;
      vld2 <= vld1;
      if srst_i = '1' then
        vld2 <= '0';
      end if;
    end if;
  end process p_scale;

  -- Moves y a fraction alpha of the way towards x
  p_update : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld2 = '1' then
        acc <= acc + resize(shift_right(step, ALPHA_BITS), ACC_W);
      end if;
      vld3 <= vld2;
      if srst_i = '1' then
        acc  <= (others => '0');
        vld3 <= '0';
      end if;
    end if;
  end process p_update;

  data_o <= resize(shift_right(acc, FRAC_BITS), DATA_W);
  vld_o  <= vld3;

end rtl;
