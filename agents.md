# FM_RECEIVER project
The aim is to create an FM Receiver using an unused channel of a ZCU208 for fun.
The project will be set up such that the ADC is sampling raw IQ at 4.9152GHZ which is very overkill.
The NCO will be set at 105.5MHz, then the inbuild RFDC will use its div20 decimator such that the output is 4915.2MHz/20 = 245.76 running at one sample per clock cycle(16bits I and 16bits Q)

The aim of the project is the decimate this furher to 480kHz in div2 stages using the sub/VHDL_COMMON/src/dsp/polyphase_decimator.vhd modules
where it mostly uses coefficients FIR3, then second lastly FIR2, and lastly FIR1A.

This will then cover the estimated carsons BW = 2(75+99) =348kHz.

Then the goal is to demodulate the signal, and firstly extract out the mono channel, and initially capture that data in a BRAM ILA.

# Rules
all modules should follow a coding style with elements such as
_o for outputs
_i for inputs
p_ for process
All proccesses should have a name
All processes and instantiations should have a description above descibing what it is doing.
All modules that are not packages must have a cocotb pytest marked prod.
All testbenches should be run in .github/workdlows/run_testbenches.yml through pytest -n auto -m prod
wav files and binary files are not to be committed into git

# Simulator
Use the latest NVC simulator and cocotb testbenches.

# Python simulation
Python simulation in py_sim should create a full python simulation of the firmeare to be produced
pysim/generate_fm_signal.py should input my_was_short.py, and create an FM signal representative of a real world broadcast
pysim/decimate.py should simulate the decimation down to 480kHz and output a binary file
pysim/demodulate.py should take in the output of decimate.py, and demodulate the mono, and stereo audio


