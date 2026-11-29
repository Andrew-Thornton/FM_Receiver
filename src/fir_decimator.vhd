-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : Decimating FIR filter with a single shared multiplier
--
-- Keeps one output in DECIMATION, computing only those:
--
--   y[m] = sum_k h[k] * x[D*m + D-1 - k],  k = 0 .. TAPS-1,  D = DECIMATION
--
-- so output m follows input D*m + D-1, and x[n] = 0 before the first input
-- after reset. data_o is y >> GAIN_BITS, saturated to DATA_W bits.
--
-- Samples are written to a RAM of DEPTH >= TAPS + DECIMATION entries, so the
-- inputs that arrive while an output is being computed never overwrite a
-- sample it still needs. The RAM is not reset: samples older than the reset
-- are masked to 0 by counting how many have been written since.
--
-- Each output takes one multiply per tap, one per clock, so DECIMATION
-- inputs must span at least TAPS + 1 clocks.
--
-- Pipeline, per output
--   clock 0             : input D*m + D-1 written, sequencer started
--   clocks 1..TAPS      : sample and coefficient for tap k read
--   +1 clock            : product
--   +1 clock            : accumulate, the last tap completes the sum
--   +1 clock            : data_o / vld_o
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.all;
use vhdl_common.common_types_pkg.all;

library work;
use work.fm_demod_pkg.all;

entity fir_decimator is
  generic(
    DATA_W       : positive := 18;
    TAPS         : positive := AUDIO_LPF_TAPS;
    COEF_BITS    : positive := AUDIO_LPF_COEF_BITS;
    COEFFICIENTS : array_signed_t(0 to TAPS-1)(COEF_BITS-1 downto 0) := AUDIO_LPF_COEF;
    GAIN_BITS    : natural  := AUDIO_LPF_GAIN_BITS;
    DECIMATION   : positive := AUDIO_DECIMATION
  );
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    data_i : in  signed(DATA_W-1 downto 0);
    vld_i  : in  std_logic;
    data_o : out signed(DATA_W-1 downto 0);
    vld_o  : out std_logic
  );
end fir_decimator;

architecture rtl of fir_decimator is

  constant ADDR_W : positive := ceil_log2(TAPS + DECIMATION);
  constant DEPTH  : positive := 2**ADDR_W;
  constant PROD_W : positive := DATA_W + COEF_BITS;
  constant ACC_W  : positive := PROD_W + ceil_log2(TAPS);

  -- y >> GAIN_BITS clamped to DATA_W bits
  function saturate(x : signed) return signed is
    constant MAX : signed(DATA_W-1 downto 0) := ('0', others => '1');
    constant MIN : signed(DATA_W-1 downto 0) := ('1', others => '0');
  begin
    if x > MAX then
      return MAX;
    elsif x < MIN then
      return MIN;
    end if;
    return resize(x, DATA_W);
  end function saturate;

  type ram_t is array (0 to DEPTH-1) of signed(DATA_W-1 downto 0);
  signal ram : ram_t := (others => (others => '0'));

  -- input side
  signal wr_ptr : unsigned(ADDR_W-1 downto 0) := (others => '0');
  signal fill   : natural range 0 to TAPS := 0;
  signal phase  : natural range 0 to DECIMATION-1 := 0;

  -- sequencer: tap k reads the sample at base - k
  signal busy      : std_logic := '0';
  signal tap       : natural range 0 to TAPS-1 := 0;
  signal base      : unsigned(ADDR_W-1 downto 0) := (others => '0');
  signal base_fill : natural range 0 to TAPS := 0;
  signal rd_addr   : unsigned(ADDR_W-1 downto 0);

  -- stage 1, operands read
  signal rd_vld   : std_logic := '0';
  signal rd_first : std_logic := '0';
  signal rd_last  : std_logic := '0';
  signal rd_zero  : std_logic := '0';
  signal rd_data  : signed(DATA_W-1 downto 0) := (others => '0');
  signal rd_coef  : signed(COEF_BITS-1 downto 0) := (others => '0');

  -- stage 2, product
  signal mul_vld   : std_logic := '0';
  signal mul_first : std_logic := '0';
  signal mul_last  : std_logic := '0';
  signal product   : signed(PROD_W-1 downto 0) := (others => '0');

  -- stage 3, accumulator
  signal acc      : signed(ACC_W-1 downto 0) := (others => '0');
  signal acc_done : std_logic := '0';

  -- output
  signal result     : signed(DATA_W-1 downto 0) := (others => '0');
  signal result_vld : std_logic := '0';

begin

  rd_addr <= base - to_unsigned(tap, ADDR_W);

  -- Sample RAM, written with each input and read by the sequencer
  p_ram : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld_i = '1' then
        ram(to_integer(wr_ptr)) <= data_i;
      end if;
      rd_data <= ram(to_integer(rd_addr));
    end if;
  end process p_ram;

  -- Counts inputs, and on every DECIMATION'th starts the sequencer over the
  -- TAPS taps from the sample just written
  p_control : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if busy = '1' then
        if tap = TAPS-1 then
          busy <= '0';
        else
          tap <= tap + 1;
        end if;
      end if;

      if vld_i = '1' then
        wr_ptr <= wr_ptr + 1;
        if fill < TAPS then
          fill <= fill + 1;
        end if;
        if phase = DECIMATION-1 then
          phase <= 0;
          busy  <= '1';
          tap   <= 0;
          base  <= wr_ptr;
          if fill < TAPS then
            base_fill <= fill + 1;
          else
            base_fill <= TAPS;
          end if;
        else
          phase <= phase + 1;
        end if;
      end if;

      assert srst_i = '1' or vld_i /= '1' or phase /= DECIMATION-1 or busy = '0' or tap = TAPS-1
        report "fir_decimator: an output started before the previous one finished, " &
               "DECIMATION inputs must span at least TAPS + 1 clocks"
        severity error;

      if srst_i = '1' then
        wr_ptr    <= (others => '0');
        fill      <= 0;
        phase     <= 0;
        busy      <= '0';
        tap       <= 0;
        base_fill <= 0;
      end if;
    end if;
  end process p_control;

  -- Reads tap k's coefficient alongside its sample, and flags samples from
  -- before the reset, which count as zero
  p_read : process(clk_i)
  begin
    if rising_edge(clk_i) then
      rd_vld  <= busy;
      rd_coef <= COEFFICIENTS(tap);
      if tap = 0 then
        rd_first <= '1';
      else
        rd_first <= '0';
      end if;
      if tap = TAPS-1 then
        rd_last <= '1';
      else
        rd_last <= '0';
      end if;
      if tap >= base_fill then
        rd_zero <= '1';
      else
        rd_zero <= '0';
      end if;
      if srst_i = '1' then
        rd_vld <= '0';
      end if;
    end if;
  end process p_read;

  -- Multiplies each sample by its coefficient
  p_multiply : process(clk_i)
  begin
    if rising_edge(clk_i) then
      mul_vld   <= rd_vld;
      mul_first <= rd_first;
      mul_last  <= rd_last;
      if rd_zero = '1' then
        product <= (others => '0');
      else
        product <= rd_data * rd_coef;
      end if;
      if srst_i = '1' then
        mul_vld <= '0';
      end if;
    end if;
  end process p_multiply;

  -- Sums the TAPS products of an output
  p_accumulate : process(clk_i)
  begin
    if rising_edge(clk_i) then
      acc_done <= '0';
      if mul_vld = '1' then
        if mul_first = '1' then
          acc <= resize(product, ACC_W);
        else
          acc <= acc + resize(product, ACC_W);
        end if;
        acc_done <= mul_last;
      end if;
      if srst_i = '1' then
        acc_done <= '0';
      end if;
    end if;
  end process p_accumulate;

  -- Scales the sum for unity DC gain and saturates it
  p_output : process(clk_i)
  begin
    if rising_edge(clk_i) then
      result_vld <= acc_done;
      if acc_done = '1' then
        result <= saturate(shift_right(acc, GAIN_BITS));
      end if;
      if srst_i = '1' then
        result_vld <= '0';
      end if;
    end if;
  end process p_output;

  data_o <= result;
  vld_o  <= result_vld;

end rtl;
