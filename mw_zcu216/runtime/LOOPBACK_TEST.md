# First test on the board: XM650 loopback card, no antennas, no motor

Everything here is prepared and tested on a PC only. **Nothing has run on a board.** Each step on the board needs the user's
yes at that time. Limits of the checks: architecture repository, `docs/host_software_architecture.html` chapter 9.

## What is there, what is missing

| Part | State on 2026-12-25 |
|---|---|
| Runtime server `radar_runtime.py` | done for captures at one height; tested with a model of the radar design, also with the real host software |
| Access to the board `hw_board.py` | written. Converter set-up tested against a fake rftool; registers, DMA, identity and temperature not tested at all |
| Converter commands, 3.35 and 4.65 GHz | `profiles/`, recorded from MATLAB R2021a without a board. They differ in the 32 mixer commands; `loopback` also has 32 zone commands and inverse sinc 0, added by us |
| The checks 0 to 9 | `loopback_checks.py`; check 6 writes files, level and noise are compared by a program of the architecture session (not there yet) |
| Image for the latency test (DataLogging) | exists, on the SD card since the last use |
| **Radar image (window_if)** | **does not exist.** Implementation session: only the radar block was synthesized, for another chip size; the timing is unknown. It starts the build after the user's yes |

Needed with the radar image, all from the same build: `.bit`, `.dtb`, the init folder, `register_map.json`, the value of
`IPCore_Timestamp`, and a timing report without violations.

## Order

**A. Before power-on.** Loopback card fitted, no antennas, no motor cable. Copy the whole SD card to a PC first: the old backups are lost.

**B. DataLogging image: board and latency.** `BRINGUP.md` stages 1 to 3, then `../latency_kit/PLAN.md`. This shows clock, converters and
card without anything new, and gives the fixed MTS targets.

**C. Load the radar image** (the board restarts):

    python ../latency_kit/program_fpga.py --ip ADDRESS --bit X.bit --dtb X.dtb --init-dir INIT --rd-name NAME

**D. Settings and server on the board.** N is the `IPCore_Timestamp` of the build. The targets of B go into `mts` of both `profile.json`.

    cp BUILD/register_map.json .                                          (the map must be the one of this image)
    python make_profiles.py card --bit X.bit --build N OUT
    scp -r OUT root@zcu216-radar:/mnt/radar
    scp radar_runtime.py hw_board.py board_setup.py frame_header.py register_map.json root@zcu216-radar:/tmp/
    ssh root@zcu216-radar python3 /tmp/radar_runtime.py

MATLAB must be disconnected: rftool serves one program. The server is started by hand in this phase, not at power-up.

**E. The checks**, from the PC:

    python loopback_checks.py --board ADDRESS --label pc01 --only 0,9,1,2,3,5,6,8 --out RESULTS
                                                                                             if check 0 fails: stop
    python loopback_checks.py --board ADDRESS --label pc01 --only 4 --out RESULTS        once after each of 5 power-ups, pc01 to pc05
    python loopback_checks.py --board ADDRESS --label long --only 7 --gain G --out RESULTS       one hour

Use the gain that check 1 found (`--gain G`) whenever check 1 is left out. After a power-up do the start of the server in D again; `/tmp` is empty then.

**F. The host software**: `run.py --board ADDRESS`, profile `loopback`. It refuses to scan and refuses a calibration, both as it should.
Its register map must first be the one of the image.

## To look at first on the board

1. The name of the DMA device with the radar image. `hw_board.py` takes the one device with `s2mm` in its name and stops if there is not exactly one.
2. Check 0: zone, calibration mode and inverse sinc, read back by the server (`status.setup.converters`). See the next chapter.
3. Direction of the spectrum (check 3). Expected **normal**: MATLAB folds the frequency itself (DAC 4650 - 4915.2 = -265.2 MHz, ADC
   -4650 + 2 x 2457.6 = +265.2 MHz). Both are inside +-Fs/2, so the 2020.2 driver does not turn the sign for an even zone
   (`xrfdc_mixer.c`, `XRFdc_SetMixerSettings`). 3.35 GHz follows the same rule (-1565.2 and -892.4 MHz). Calculated, not measured.
4. Rate of the server on the board's processor and its longest pause. The PC tests say nothing about it.

## The Nyquist zone: MATLAB R2021a does not set it

- `setup_rfdc` gives `NyquistZone` to `configureADCChannel` / `configureDACChannel` and calls `applyCalibrationMode`, never `applyNyquistZone`.
- Even with both called directly, nothing is sent once the mixers are configured. Without mixers both are sent (32 zone and 16 calibration
  commands). Tried with `soc.RFDataConverter` against `record_converters.py`, 5 runs. MATLAB reads nothing first, so the stand-in's
  answers are not the reason.
- So the zone of the FPGA image stays in force. The DataLogging image (`system_usp_rf_data_converter_0_0.xci`) has zone 1 for all ADCs and DACs.
  Expected in the radar today: DAC in normal mode, about 5 dB below mix mode at 3.35 GHz (architecture's calculation, ideal converter).
  With the inverse sinc of today about 4 dB (architecture, later value). **Not read back on a board yet.** The radar profile `245.76` is unchanged.
- `245.76-zone2` is prepared for a test and **switched off** (`disabled` in its `profile.json`): only the DAC in zone 2, inverse sinc 0; the ADC stays in
  its odd zone. The user approved the test as part of the first test with the RF board (told by the architecture session, 2026-12-26); the run
  itself still needs the user's yes at that time. Order: zones read back, lower TX gain first because it drives the RF board harder, own
  calibration and own delay, then both settings in one still scene. It is not part of the loopback test.
- Comparing the ADC calibration modes at 3.35 GHz needs a tile restart. Not built, and the user has not been asked about it.
- The server gives the settings read back also in `hello.converters`; the host software stores `hello` in every recording.
- `loopback` sets zone 2 for all 32 channels, after the tiles have started and before the mixers. The NCO values are inside +-Fs/2, so the
  2020.2 driver does not turn a sign because of it. For a Gen 3 ADC the command changes only a bit of the time-skew calibration.
- Inverse sinc: value 1 is the filter for zone 1, value 2 the one for zone 2 (Gen 3; PG269, `XRFdc_SetInvSincFIR`). It is 0 in `loopback`: the
  filter of zone 2 is flat only within 80% of the zone, the signal reaches the upper end, and mix mode itself falls by only 0.7 dB there.
- ADC calibration mode: mode 2 is for 0 to 0.4 Fs after folding (PG269). The loopback signal is at 19 to 511 MHz = 0.01 to 0.21 Fs, so mode 2 is
  right. It is only read, not written: a change needs a restart of the tile. The 2020.2 driver shows the automatic mode as 2 too. At 3.35 GHz the
  signal is at 647 to 1138 MHz = 0.26 to 0.46 Fs, partly in the range of mode 1.

## Files of check 6

`check6_LABEL_TIME_raw.npz` (raw record) and `check6_LABEL_TIME_cells.npz` (16 frames of a normal capture right after it, same gains), numpy:

| Array | In | Meaning |
|---|---|---|
| `rx`, `tx` | raw | int16 [4, 32768, 2]: channel RX1..4 / TX1..4, sample at 491.52 MS/s, I and Q. Same index = same clock at the ports of the IP. `tx` is behind the TX gain |
| `start` | raw | `Snap_Start`: number of the first sample, 0 = first sample of the transmit waveform |
| `cells` | cells | int16 [frame, range, speed, RX, TX, 2], I and Q; speed 0 is index 64 of 128 |
| `header` | both | JSON text: the decoded header of the first frame (`frame_header.py`) |
| `registers` | both | JSON text: all readable registers at the capture. Gains: `TxIntGain_Ch0..3`, `RxGain_Shift_Ch0..3`, `Range_Gain` and `Range_Gain_RX1..4` (255 = use `Range_Gain`), `Acc_Shift`, `Acc_Num`, `Out_Shift`; delay: `PhyCal_Delay`, `Window_Index` |
| `setup`, `build`, `format` | both | JSON text: profile, alignment, converter settings; build number; 1 |

Read: `z = numpy.load(f); json.loads(str(z["registers"]))`. With `--fake` record and cells are made independently (random signal, invented level):
they show the format only.

## Tests on a PC

    python radar_runtime.py --fake                 a board without hardware; then run.py --board 127.0.0.1 of the host software
    python loopback_checks.py --fake               the checks against it
    python test_radar_runtime.py                   19 tests of the server
    python test_loopback_checks.py                 10 tests: the checks must find faults that are put in
    python test_hw_board.py                        4 tests of the converter set-up
