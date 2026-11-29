-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : Stereo subcarrier mixer
--
-- Splits the MPX into the two signals the audio low-pass filters:
--   s_o = mpx                                      L+R at 0-15 kHz
--   d_o = (mpx * sub) >> (SUB_W-1)                 L-R mixed down to 0-15 kHz
-- with sub the 38 kHz subcarrier from pilot_pll, a signed fraction of 1.
-- Mixing halves L-R; stereo_matrix puts the x2 back. sub_i must not be
-- -2**(SUB_W-1), which pilot_pll's table never gives, so d_o fits MPX_W
-- bits.
--
-- One clock of latency, a new input may arrive every clock.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity stereo_mixer is
  generic(
    MPX_W : positive := 18;
    SUB_W : positive := 16
  );
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    mpx_i  : in  signed(MPX_W-1 downto 0);
    sub_i  : in  signed(SUB_W-1 downto 0);
    vld_i  : in  std_logic;
    s_o    : out signed(MPX_W-1 downto 0);
    d_o    : out signed(MPX_W-1 downto 0);
    vld_o  : out std_logic
  );
end stereo_mixer;

architecture rtl of stereo_mixer is

  signal product : signed(MPX_W+SUB_W-1 downto 0) := (others => '0');
  signal s_r     : signed(MPX_W-1 downto 0) := (others => '0');
  signal vld_r   : std_logic := '0';

begin

  -- Multiplies the MPX by the subcarrier, and keeps the MPX alongside it
  -- as the L+R path
  p_mix : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld_i = '1' then
        product <= mpx_i * sub_i;
        s_r     <= mpx_i;
      end if;
      vld_r <= vld_i;
      if srst_i = '1' then
        vld_r <= '0';
      end if;
    end if;
  end process p_mix;

  s_o   <= s_r;
  d_o   <= resize(shift_right(product, SUB_W-1), MPX_W);
  vld_o <= vld_r;

end rtl;
