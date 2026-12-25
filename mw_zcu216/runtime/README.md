# Runtime app for the ZCU216 radar (first pieces)

The goal: our own runtime on the board, driven from a Python remote app over 1GbE, in place of MATLAB. This folder
holds its pieces as they are built and tested. Python, standard library unless stated; the board has Python 3.7.

| File | What | Checked by |
|---|---|---|
| `frame_header.py` | Frame header FH 4.2 of the window_if output stage: version 1 (8 words), version 2 (10 words, gain control) and version 3 (11 words, `cal_id`). Skips by the header's own length (byte 6), so a later, longer header still parses; "RSNP" snapshot headers raise `SnapshotHeader` | `test_frame_header.py`: 116 checks, on Windows Python 3.11 and the board's Python 3.7.6 (image root file system under qemu) |
| `board_setup.py` | Runs on the board: clock, converter and MTS check, repeated MTS, command files. Steps in `BRINGUP.md` | `test_board_setup.py`: 20 checks with a fake rftool, Windows Python 3.11 and the board's 3.7.6. Not yet on the board |
| `radar_runtime.py` | The server on the board that the host software talks to (protocol version 3): set-up by profile, registers, captures at one height, raw records, link test. Never writes a motor register; no scan, no loading of images | `test_radar_runtime.py` against `hw_fake.py`, a model of the radar design with the loopback card; also with the host software itself. Not yet on the board |
| `hw_board.py` | Registers, DMA, converters, identity on the real board | `test_hw_board.py`: only the converter set-up, with a fake rftool |
| `loopback_checks.py` | The nine checks of the first test with the loopback card, from the PC. Steps in `LOOPBACK_TEST.md` | `test_loopback_checks.py`: faults put into the model must be found |
| `profiles/`, `make_profiles.py`, `record_converters.py/.m` | Converter commands for 3.35 and 4.65 GHz, as MATLAB R2021a sends them, recorded without a board; settings for the SD card | two recordings of 4.65 GHz are equal |
| `make_fh_vectors.m` | Test vectors from the implementation's own encoder: `header_words` of `mimo_ofdm_radar/test_script/test_readout_w6.m` (ofdm_radar-impl_simhdl-dsp_radar, branch fast_el_scan), copied as it is into a temporary folder and called with 7 cases (v1, v2 and v3: clamps, flags, gains, Cal_Id, the Blackman bit, Acc_Num 1024) | MATLAB R2021a; writes `testvec/` (same bytes on a second run) |

**Header v4 is provisional.** The parser decodes it from the architecture draft (`docs/frame_header_encoder.html` 4.4,
0d35df4, 07cf69d): end record, host tag, kept number, planned frames, frame length, chip drops, CRC-32. The user approved it on
condition of the implementation's hardware review. The v4 test headers are the encoder's v3 bytes plus the draft fields;
replace them with encoder vectors when they come. A damaged v4 header raises `HeaderCheckError`; `find_header` goes to
the next good one.

**A v4 packet has at least 576 bytes** (72 words), filled with zeros: a packet of 64 words or fewer can stop the ADI
axi_dmac 4.3.b for good (implementation's system simulation, 2026-12-23). An end record is 576 bytes, not 112. Go to
the next packet with `frame_bytes` (byte 96, fill included), read the cells with `cell_bytes`, and forward packets
unchanged. Versions 1 to 3 have no fill.

Two rules (architecture FH 4.4, 31f255f), **on hold since 2026-12-23**: the user wants both fixed in the chip (fill to 576
bytes also with the header off; range table filled before the first trigger). Not built yet. They count only for a
bitstream without these fixes:
- Never run with `Out_HeaderEn` = 0 and one-channel frames of 128 cells or fewer: nothing is filled then, and the DMA can
  stop for good. Normal use: header always on.
- After every power-up, bitstream load or IP reset, make one short capture without motor movement and throw it away. The
  first one starts a frame time later than all others.

Header layout: bytes 0–63 in `mimo_ofdm_radar/docs/window_if_output_stage.html`, bytes 64–79 in
`window_if_gain_control_hw.html` chapter 7 (implementation repository). Bytes 0–3 magic "RHDR", **4–5 version
(u16)**, 6 length in words, **7 flags** (b1 first frame, b2 last frame of the capture, b3 frames dropped before).

Header v3 is the window_if default since fast_el_scan 8e1b553 (`HeaderWords = 11` in model_init.m; 10 builds v2, 8 v1).
The parser reads all three, so a board with an older bitstream works too.

Frame length in bytes = header (8 x byte 6) + cells, with n = range bins sent (bytes 46-47) and N = Doppler bins
(bytes 42-43): all 16 channels 64 n N; one channel 8 ceil(n N / 2), because the last 8-byte word of an odd frame is
filled with a zero sample. n = 0 is a header alone (window_if_output_stage.html). For v4 the shortest packet above applies.

Header v3 (approved 2026-12-15) = v2 plus word 10: bytes 80–81 Cal_Id (u16), 82–87 zero; version 3, length 11. The
host writes Cal_Id at register x398 (0 = the IP applies no calibration) and the IP holds it per capture. In the
encoder since fast_el_scan 8e1b553; the test vectors are from 466cf42, where byte 36 bit 7 also became live (the
Blackman range window). `cal_id` is in the result for v3 only: v1 and v2 do not say what the IP applied.

    python test_frame_header.py
    matlab -batch "make_fh_vectors"            % only when the header changes; then commit testvec/

## Planned (not built)

| Feature | Reference | Depends on |
|---|---|---|
| Capture loop on the real board (written in `hw_board.py`, not run): IIO/DMA blocks of at least one frame each, several queued | DMA rules R1–R5 (implementation repo `docs/window_if_system_sim.html` ch. 5); frame size = header + cells | a window_if bitstream on the board |
| Rx gain loop (G7) | architecture repo `docs/gain_and_level_control.html` ch. 5, `sim/sim_gain_control.py` `loop_step`; replay test `results/gain_control/rx.json` | G4 readback (Gain_RdSel / Gain_Seq), header v2 |
| Array calibration from the RD map | architecture repo `docs/array_calibration.html` ch. 4, `sim/sim_array_cal.m` (runs in R2021a; the architecture session adds a per-step vectors export when the port starts) | capture loop; fixed MTS (W5), else steps 1–2 after every power cycle; the host math ported to Python and checked against those vectors; register words by a port of the implementation's `pair_cal.words` |
| Subcarrier loading (user's order, D28): a table of 512 words written while the IP is idle, a switch register (0 = full band), a u32 loading number that comes back in header v4 byte 104 | architecture repo `docs/subcarrier_loading.html` ch. 4 | the hardware package; registers not fixed. The parser accepts any value at byte 104, does not return it yet |
| Board set-up: named profiles for CLK104 clock, FPGA image, converters and MTS, chosen by the host with one command | `SETUP_PROTOCOL.md` (draft; the user decided the split on 2026-12-23) | built in `radar_runtime.py` without loading an image; to be run on the board |
| Board discovery, SSH, bitstream programming | `../cnx_sdcard/host/find_zcu216.py`, `../latency_kit/zcu216_link.py`, `../latency_kit/program_fpga.py` | in use |

Calibration rules agreed with the architecture session (GC 7.5, 7.8, 7.9, 13; AC 4):
- The app owns the trigger during a calibration (scan mode 0): write the whole register set, then trigger. The
  Capture Guard latches PhyCal_Delay, RxLine, TxLine, PairCal_Delay, PairCal_Phase and the allocation registers
  together while the IP is idle, and holds them for the whole capture; a trigger in the middle of the writes takes a
  mixed set. The motor and encoder never start captures.
- Gains, window registers and RadarMat_ChIdx are not latched: never change them during a capture.
- Calibration captures use Acc_Flip 3 (AC 5.5). With Acc_Flip 0 the Doppler FFT's rounding line sits on the
  zero-velocity cell, the only cell the calibration reads: pair values come out 7.3° rms off and P1/P2 lose
  1.1–1.5 dB. With Acc_Flip 3 the 16-bit output gives the floating-point result (0.09° rms). Step 0 therefore sets all
  calibration registers 0, RadarMat_ChIdx 255, Out_DopplerNum 1, Acc_Flip 3, header on. Whether Acc_Flip 3 is also
  the runtime's general default (GLC decision 7) is still the user's decision.
- At P = 2, PhyCal_Delay counts clocks (samples / 2); the odd sample goes into PairCal_Delay (a PL of 125.24 samples
  gives register 62 plus a pair delay of 1.24). The calibration note gives values in samples.
- Step 1 sweeps PhyCal upward and stops at the first clean step: for a PL under 224 samples (this board, about 125)
  that is 8 captures at PhyCal 0. The longer restart guard matters only for a PL above about 400.
- Cal_Id (x398) belongs to the register set: write it with the calibration registers while no capture runs, then
  trigger. Software must not apply a calibration to a frame whose Cal_Id is not 0: the IP already did.
- The calibration file lives on the PC with a copy on the SD card.

IP features the app will drive (architecture session, 2026-12-15). WP1 is built (implementation fast_el_scan 466cf42,
alignment note ch. 15) and its registers are fixed; everything is off by default. The others are not built yet:

| IP feature | What the app does | In the header |
|---|---|---|
| WP1, built: Acc_Num up to 1024 (D14) and the Blackman range window (O12) | Acc_Num x250 (u16, 1–1024; 0 acts as 1, above 1024 as 1024): use 1, 2 and multiples of 4 (multiples of 4 in SubcAlloc_Mode 3). Frame time = Acc_Num × 0.2 ms; data rate = 20.48 MB/s × Out_DopplerNum / Acc_Num. Acc_Shift x254 (0–8; 9–15 act as 8): the noise in the range RAM at 10–20 codes, about one more bit per 4× more accumulation (ST 3.10). Acc_SatStart x39C: first range bin the clip counter counts, taken over with Acc_Num. For long sums, Range_Gain puts the division words near −7 dBFS so the noise dithers the range IFFT (implementation 15.3). RangeWin_Type x3A0: 0 Hamming (default), 1 Blackman, held per capture by the Capture Guard; recommended Blackman for a radar standing still at every Acc_Num, Hamming for a moving radar at 16 (AW 1.3) | Acc_Num (bytes 32–33), Acc_Shift (byte 35), Blackman (byte 36 bit 7, `blackman`) |
| SubcAlloc_Mode 3, rotating comb (O4) | Acc_Num a multiple of 4. Default only after a board test and the user's OK | byte 48 pattern state: comb phase in mode 3, LFSR state in mode 1 |
| WP2: convergent rounding in the range IFFT (D21) | Nothing: no register. The IP's output changes by LSBs: compare board data bit for bit only with references made after WP2 | — |
| Replay table (FPGA build option) | Loads recorded symbols through address/data registers from x3A4 (WP3; the exact map follows); Replay_Enable switches it on. For the W4 board proof | proposed: SubcAlloc_Mode field = 7 |
| Elevation scan, two modes (FPGA only): Scan_Mode 1 = stepped (one frame per point), 2 = moving (one long move, every frame) | Writes Scan_MotorMode, then Scan_Start, and keeps the frames per point. Scan_MotorMode picks the motor driver's pre-programmed operation data, which sets the direction, step size and speed: byte 0 for stepped (0 = small step up, default; 1 = small step down), byte 1 for moving (2 = large step up, default; 3 = large step down). Registers from x2E0 (SM 6) | scan mode 0–2 (byte 7 bits 6:4), point error (byte 7 bit 7, not decoded yet), scan point (byte 14) |
