# First test on the board: XM650 loopback card, no antennas, no motor

Everything here is prepared and tested on a PC only. **Nothing has run on a board.** Each step on the board needs the user's
yes at that time. Limits of the checks: architecture repository, `docs/host_software_architecture.html` chapter 9.

## What is there, what is missing

| Part | State on 2026-12-25 |
|---|---|
| Runtime server `radar_runtime.py` | done for captures at one height; tested with a model of the radar design, also with the real host software |
| Access to the board `hw_board.py` | written. Converter set-up tested against a fake rftool; registers, DMA, identity and temperature not tested at all |
| Converter commands, 3.35 and 4.65 GHz | `profiles/`, recorded from MATLAB R2021a without a board; the two differ only in the 32 mixer commands |
| The nine checks | `loopback_checks.py`; check 6 only in part: level and noise need the model of the chip on the PC |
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

    python loopback_checks.py --board ADDRESS --label pc01 --only 9,1,2,3,5,6,8 --out RESULTS
    python loopback_checks.py --board ADDRESS --label pc01 --only 4 --out RESULTS        once after each of 5 power-ups, pc01 to pc05
    python loopback_checks.py --board ADDRESS --label long --only 7 --gain G --out RESULTS       one hour

Use the gain that check 1 found (`--gain G`) whenever check 1 is left out. After a power-up do the start of the server in D again; `/tmp` is empty then.

**F. The host software**: `run.py --board ADDRESS`, profile `loopback`. It refuses to scan and refuses a calibration, both as it should.
Its register map must first be the one of the image.

## To look at first on the board

1. The name of the DMA device with the radar image. `hw_board.py` takes the one device with `s2mm` in its name and stops if there is not exactly one.
2. `GetNyquistZone` and `GetCalibrationMode` for all channels. MATLAB's recording has no command for either, although `setup_rfdc` asks for
   both. So the values of the FPGA image may stay in force. The ADC is in zone 3 at 3.35 GHz (odd) and in zone 4 at 4.65 GHz (even).
   A zone command for `loopback` is not in the profile; it would be a change to agree on.
3. Direction of the spectrum (check 3). Expected **normal**: MATLAB folds the frequency itself (DAC 4650 - 4915.2 = -265.2 MHz, ADC
   -4650 + 2 x 2457.6 = +265.2 MHz). Both are inside +-Fs/2, so the 2020.2 driver does not turn the sign for an even zone
   (`xrfdc_mixer.c`, `XRFdc_SetMixerSettings`). 3.35 GHz follows the same rule (-1565.2 and -892.4 MHz). Calculated, not measured.
4. Rate of the server on the board's processor and its longest pause. The PC tests say nothing about it.

## Tests on a PC

    python radar_runtime.py --fake                 a board without hardware; then run.py --board 127.0.0.1 of the host software
    python loopback_checks.py --fake               the nine checks against it
    python test_radar_runtime.py                   18 tests of the server
    python test_loopback_checks.py                 8 tests: the checks must find faults that are put in
    python test_hw_board.py                        3 tests of the converter set-up
