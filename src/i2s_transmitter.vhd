-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : Stereo I2S transmitter (clock master)
--
-- Sends left/right samples as standard (Philips) I2S, the format the
-- MAX98357A expects:
--   * bclk_o is clk_i / BCLK_DIV, and lrclk_o is bclk_o / (2*SLOT_W)
--   * lrclk_o is low for the left word and high for the right
--   * each word goes MSB first, starting one bclk after its lrclk_o edge,
--     padded with zeros to SLOT_W bits
--   * lrclk_o and data_o change as bclk_o falls; the receiver samples them
--     as it rises
-- bclk_o, lrclk_o and data_o are registers clocked by clk_i, so there is no
-- new clock domain. With clk_i = 245.76 MHz, BCLK_DIV = 80 and SLOT_W = 32,
-- bclk_o is 3.072 MHz and lrclk_o 48 kHz, 64 bclk per frame.
--
-- left_i / right_i are held on vld_i. Each frame, as lrclk_o falls, takes
-- the latest pair to arrive since the previous frame started, or sends
-- silence if none did. When pairs arrive once per frame, every
-- BCLK_DIV*2*SLOT_W clocks as the demodulator gives them, each is sent
-- exactly once, at most one frame after it arrives.
--
-- The first MUTE_FRAMES frames after reset are silent, so the speakers do
-- not pop while the demodulator's PLL locks and its filters fill.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity i2s_transmitter is
  generic(
    DATA_W      : positive := 16;
    SLOT_W      : positive := 32;
    BCLK_DIV    : positive := 80;
    MUTE_FRAMES : natural  := 0
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    left_i  : in  signed(DATA_W-1 downto 0);
    right_i : in  signed(DATA_W-1 downto 0);
    vld_i   : in  std_logic;
    bclk_o  : out std_logic;
    lrclk_o : out std_logic;
    data_o  : out std_logic
  );
end i2s_transmitter;

architecture rtl of i2s_transmitter is

  constant HALF_DIV   : positive := BCLK_DIV / 2;
  constant FRAME_BITS : positive := 2 * SLOT_W;

  subtype frame_t is std_logic_vector(FRAME_BITS-1 downto 0);

  -- a sample MSB-aligned in its SLOT_W bit slot, zeros below it
  function slot(sample : signed) return std_logic_vector is
    variable word : std_logic_vector(SLOT_W-1 downto 0) := (others => '0');
  begin
    word(SLOT_W-1 downto SLOT_W-DATA_W) := std_logic_vector(sample);
    return word;
  end function slot;

  -- held pair, waiting for the next frame
  signal pending_left  : signed(DATA_W-1 downto 0) := (others => '0');
  signal pending_right : signed(DATA_W-1 downto 0) := (others => '0');
  signal pending_full  : std_logic := '0';

  -- bclk divider; bclk_falls marks the clock on which bclk goes low
  signal div_count  : natural range 0 to HALF_DIV-1 := 0;
  signal bclk       : std_logic := '0';
  signal bclk_falls : std_logic;

  -- frame position of the bit on data_o, and the bits still to send
  signal bit_count   : natural range 0 to FRAME_BITS-1 := FRAME_BITS-1;
  signal frame_sr    : frame_t := (others => '0');
  signal lrclk       : std_logic := '1';
  signal data        : std_logic := '0';
  signal mute_count  : natural range 0 to MUTE_FRAMES := 0;

begin

  assert BCLK_DIV >= 2 and BCLK_DIV mod 2 = 0
    report "i2s_transmitter: BCLK_DIV must be even and at least 2"
    severity failure;

  assert DATA_W <= SLOT_W
    report "i2s_transmitter: DATA_W must fit in SLOT_W"
    severity failure;

  bclk_falls <= '1' when div_count = HALF_DIV-1 and bclk = '1' else '0';

  -- Divides clk_i down to bclk, toggling it every HALF_DIV clocks
  p_bclk : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if div_count = HALF_DIV-1 then
        div_count <= 0;
        bclk      <= not bclk;
      else
        div_count <= div_count + 1;
      end if;
      if srst_i = '1' then
        div_count <= 0;
        bclk      <= '0';
      end if;
    end if;
  end process p_bclk;

  -- On each falling bclk, puts the next bit on data_o and sets lrclk for
  -- it. At the start of a frame, loads the held pair (or silence while muted
  -- or when none arrived) into the shift register. The pair on vld_i is held
  -- for the next frame; it is written after the load, so one arriving on
  -- the same clock as a frame starts waits for the next frame.
  p_frame : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if bclk_falls = '1' then
        data <= frame_sr(FRAME_BITS-1);
        if bit_count = FRAME_BITS-1 then
          bit_count <= 0;
          lrclk     <= '0';
          if pending_full = '1' and mute_count = MUTE_FRAMES then
            frame_sr <= slot(pending_left) & slot(pending_right);
          else
            frame_sr <= (others => '0');
          end if;
          pending_full <= '0';
          if mute_count < MUTE_FRAMES then
            mute_count <= mute_count + 1;
          end if;
        else
          bit_count <= bit_count + 1;
          frame_sr  <= frame_sr(FRAME_BITS-2 downto 0) & '0';
          if bit_count + 1 < SLOT_W then
            lrclk <= '0';
          else
            lrclk <= '1';
          end if;
        end if;
      end if;

      if vld_i = '1' then
        pending_left  <= left_i;
        pending_right <= right_i;
        pending_full  <= '1';
      end if;

      if srst_i = '1' then
        pending_full <= '0';
        bit_count    <= FRAME_BITS-1;
        frame_sr     <= (others => '0');
        lrclk        <= '1';
        data         <= '0';
        mute_count   <= 0;
      end if;
    end if;
  end process p_frame;

  bclk_o  <= bclk;
  lrclk_o <= lrclk;
  data_o  <= data;

end rtl;
