-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : File-driven testbench for fm_receiver
--
-- Streams IQ_FILE into fm_receiver one I/Q sample per clock, as the RFDC
-- would. IQ_FILE is interleaved little-endian int16 [I, Q, I, Q, ...] at
-- 245.76 MSPS, as py_sim/generate_fm_signal.py writes iq_245M.bin.
--
-- It writes two raw files in the same int16 format:
--   AUDIO_FILE : the 48 kSPS left/right outputs [L, R, L, R, ...], which is
--                the data of a 16 bit stereo WAV
--   DEC_FILE   : the 240 kSPS decimated I/Q from dec_real_o / dec_imag_o
--
-- MAX_SAMPLES limits how many input samples are streamed, 0 for the whole
-- file. Progress is reported every PROGRESS_SAMPLES inputs. Once the input
-- ends, the clock runs DRAIN_CLOCKS more so the last outputs leave the
-- pipeline, then the output files are closed and the simulation finishes.
--
-- Pure VHDL, so NVC runs it at full speed. Run it through
-- fm_receiver_file_tb.py, which builds it, turns AUDIO_FILE into a WAV and
-- checks both files bit-exactly against the py_sim models.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use std.env.finish;

entity fm_receiver_file_tb is
  generic(
    IQ_FILE          : string   := "iq_245M.bin";
    AUDIO_FILE       : string   := "audio.bin";
    DEC_FILE         : string   := "decimated.bin";
    MAX_SAMPLES      : natural  := 0;
    PROGRESS_SAMPLES : positive := 24576000      -- 0.1 s at 245.76 MSPS
  );
end fm_receiver_file_tb;

architecture tb of fm_receiver_file_tb is

  constant CLK_PERIOD   : time     := 4068 ps;   -- ~245.76 MHz
  constant RESET_CLOCKS : positive := 10;
  constant DRAIN_CLOCKS : positive := 4096;      -- the pipeline needs < 500
  constant DATA_W       : positive := 16;

  -- one character per byte, so the files are read and written as raw bytes
  type byte_file_t is file of character;

  signal clk       : std_logic := '0';
  signal srst      : std_logic := '1';
  signal real_in   : signed(DATA_W-1 downto 0) := (others => '0');
  signal imag_in   : signed(DATA_W-1 downto 0) := (others => '0');
  signal vld_in    : std_logic := '0';
  signal dec_real  : signed(DATA_W-1 downto 0);
  signal dec_imag  : signed(DATA_W-1 downto 0);
  signal dec_vld   : std_logic;
  signal left      : signed(DATA_W-1 downto 0);
  signal right     : signed(DATA_W-1 downto 0);
  signal audio_vld : std_logic;
  signal done      : boolean := false;

  -- reads one little-endian int16
  procedure read_int16(file f : byte_file_t; value : out integer) is
    variable lo, hi : character;
    variable v      : integer;
  begin
    read(f, lo);
    read(f, hi);
    v := character'pos(lo) + 256 * character'pos(hi);
    if v >= 32768 then
      v := v - 65536;
    end if;
    value := v;
  end procedure read_int16;

  -- writes one little-endian int16
  procedure write_int16(file f : byte_file_t; value : in signed(DATA_W-1 downto 0)) is
    variable u : unsigned(DATA_W-1 downto 0);
  begin
    u := unsigned(value);
    write(f, character'val(to_integer(u(7 downto 0))));
    write(f, character'val(to_integer(u(15 downto 8))));
  end procedure write_int16;

begin

  clk <= not clk after CLK_PERIOD / 2;

  -- The receiver under test, from the RFDC's 245.76 MSPS I/Q to 48 kSPS audio
  i_dut : entity work.fm_receiver
  port map(
    clk_i       => clk,
    srst_i      => srst,
    real_i      => real_in,
    imag_i      => imag_in,
    vld_i       => vld_in,
    dec_real_o  => dec_real,
    dec_imag_o  => dec_imag,
    dec_vld_o   => dec_vld,
    left_o      => left,
    right_o     => right,
    b_vld_o     => audio_vld,
    i2s_bclk_o  => open,
    i2s_lrclk_o => open,
    i2s_data_o  => open
  );

  -- Resets the receiver, streams IQ_FILE one sample per clock, then lets
  -- the pipeline drain and signals the capture process to finish
  p_stimulus : process
    file iq_f      : byte_file_t;
    variable status : file_open_status;
    variable i_val  : integer;
    variable q_val  : integer;
    variable count  : natural := 0;
  begin
    file_open(status, iq_f, IQ_FILE, read_mode);
    assert status = open_ok
      report "fm_receiver_file_tb: cannot open IQ_FILE " & IQ_FILE
      severity failure;

    for k in 1 to RESET_CLOCKS loop
      wait until rising_edge(clk);
    end loop;
    srst <= '0';
    wait until rising_edge(clk);

    while not endfile(iq_f) and (MAX_SAMPLES = 0 or count < MAX_SAMPLES) loop
      read_int16(iq_f, i_val);
      read_int16(iq_f, q_val);
      real_in <= to_signed(i_val, DATA_W);
      imag_in <= to_signed(q_val, DATA_W);
      vld_in  <= '1';
      count   := count + 1;
      if count mod PROGRESS_SAMPLES = 0 then
        report "fm_receiver_file_tb: streamed " & integer'image(count / PROGRESS_SAMPLES) &
               " x " & integer'image(PROGRESS_SAMPLES) & " samples";
      end if;
      wait until rising_edge(clk);
    end loop;

    vld_in <= '0';
    file_close(iq_f);
    report "fm_receiver_file_tb: streamed " & integer'image(count) & " samples in total";

    for k in 1 to DRAIN_CLOCKS loop
      wait until rising_edge(clk);
    end loop;
    done <= true;
    wait;
  end process p_stimulus;

  -- Writes every left/right pair and every decimated I/Q sample, sampled on
  -- the falling edge while their one-clock valid is high, then closes the
  -- files and ends the simulation once the input has drained
  p_capture : process
    file audio_f      : byte_file_t;
    file dec_f        : byte_file_t;
    variable status   : file_open_status;
    variable n_audio  : natural := 0;
    variable n_dec    : natural := 0;
  begin
    file_open(status, audio_f, AUDIO_FILE, write_mode);
    assert status = open_ok
      report "fm_receiver_file_tb: cannot open AUDIO_FILE " & AUDIO_FILE
      severity failure;
    file_open(status, dec_f, DEC_FILE, write_mode);
    assert status = open_ok
      report "fm_receiver_file_tb: cannot open DEC_FILE " & DEC_FILE
      severity failure;

    loop
      wait until audio_vld = '1' or dec_vld = '1' or done;
      exit when done;
      wait until falling_edge(clk);
      if audio_vld = '1' then
        write_int16(audio_f, left);
        write_int16(audio_f, right);
        n_audio := n_audio + 1;
      end if;
      if dec_vld = '1' then
        write_int16(dec_f, dec_real);
        write_int16(dec_f, dec_imag);
        n_dec := n_dec + 1;
      end if;
    end loop;

    file_close(audio_f);
    file_close(dec_f);
    report "fm_receiver_file_tb: wrote " & integer'image(n_dec) & " decimated I/Q samples and " &
           integer'image(n_audio) & " left/right samples";
    finish;
  end process p_capture;

end tb;
