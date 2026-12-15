# Runtime app for the ZCU216 radar (first pieces)

The goal: our own runtime on the board, driven from a Python remote app over 1GbE, in place of MATLAB. This folder
holds its pieces as they are built and tested. Python, standard library unless stated; the board has Python 3.7.

| File | What | Checked by |
|---|---|---|
| `frame_header.py` | Frame header FH 4.2 of the window_if output stage: version 1 (8 words), version 2 (10 words, gain control) and version 3 (11 words, `cal_id`). Skips by the header's own length (byte 6), so a later, longer header still parses; "RSNP" snapshot headers raise `SnapshotHeader` | `test_frame_header.py`: 62 checks, on Windows Python 3.11 and the board's Python 3.7.6 (image root file system under qemu) |
| `make_fh_vectors.m` | Test vectors from the implementation's own encoder: `header_words` of `mimo_ofdm_radar/test_script/test_readout_w6.m` (ofdm_radar-impl_simhdl-dsp_radar, branch fast_el_scan), copied as it is into a temporary folder and called with 4 cases (v1 and v2, clamps, flags, gains) | MATLAB R2021a; writes `testvec/` (same bytes on a second run) |

Header layout: bytes 0–63 in `mimo_ofdm_radar/docs/window_if_output_stage.html`, bytes 64–79 in
`window_if_gain_control_hw.html` chapter 7 (implementation repository). Bytes 0–3 magic "RHDR", **4–5 version
(u16)**, 6 length in words, **7 flags** (b1 first frame, b2 last frame of the capture, b3 frames dropped before).

Header v2 is the window_if default since fast_el_scan 109417e (`HeaderWords = 10` in model_init.m; 8 still builds
v1). No bitstream with it is built yet: a board running an older bitstream sends v1, which the parser also reads.

Header v3 (approved 2026-12-15) = v2 plus word 10: bytes 80–81 Cal_Id (u16), 82–87 zero; version 3, length 11. The
host writes Cal_Id at register x398 (0 = the IP applies no calibration) and the IP holds it per capture. The
implementation's encoder has no v3 yet, so the v3 tests use its v2 bytes plus word 10 built from this layout; add
encoder vectors when it has. `cal_id` is in the result for v3 only: v1 and v2 do not say what the IP applied.

    python test_frame_header.py
    matlab -batch "make_fh_vectors"            % only when the header changes; then commit testvec/

## Planned (not built)

| Feature | Reference | Depends on |
|---|---|---|
| Capture loop: IIO/DMA blocks of at least one frame each, several queued; frames split by the header | DMA rules R1–R5 (implementation repo `docs/window_if_system_sim.html` ch. 5); frame size = header + cells | a window_if bitstream on the board |
| Rx gain loop (G7) | architecture repo `docs/gain_and_level_control.html` ch. 5, `sim/sim_gain_control.py` `loop_step`; replay test `results/gain_control/rx.json` | G4 readback (Gain_RdSel / Gain_Seq), header v2 |
| Array calibration from the RD map | architecture repo `docs/array_calibration.html` ch. 4, `sim/sim_array_cal.m` (runs in R2021a; the architecture session adds a per-step vectors export when the port starts) | capture loop; fixed MTS (W5), else steps 1–2 after every power cycle; the host math ported to Python and checked against those vectors; register words by a port of the implementation's `pair_cal.words` |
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

IP features to be built (architecture session, 2026-12-15); the app will drive them. Register maps are not fixed yet:

| IP feature | What the app does | In the header |
|---|---|---|
| Acc_Num up to 1024 (D14) | Uses 1, 2 and multiples of 4. Frame time = Acc_Num × 0.2 ms; data rate = 20.48 MB/s × Out_DopplerNum / Acc_Num. Acc_Shift so that the noise in the range RAM is 10–20 codes: about one more bit per 4× more accumulation (ST 3.10) | Acc_Num (byte 32), Acc_Shift (byte 35) |
| SubcAlloc_Mode 3, rotating comb (O4) | Acc_Num a multiple of 4. Default only after a board test and the user's OK | byte 48 pattern state: comb phase in mode 3, LFSR state in mode 1 |
| Replay table (FPGA build option) | Loads recorded symbols through address/data registers from x3A0; Replay_Enable switches it on. For the W4 board proof | proposed: SubcAlloc_Mode field = 7 |
| Elevation scan, two modes (FPGA only): Scan_Mode 1 = stepped (one frame per point), 2 = moving (one long move, every frame) | Writes Scan_MotorMode, then Scan_Start, and keeps the frames per point. Scan_MotorMode picks the motor driver's pre-programmed operation data, which sets the direction, step size and speed: byte 0 for stepped (0 = small step up, default; 1 = small step down), byte 1 for moving (2 = large step up, default; 3 = large step down). Registers from x2E0 (SM 6) | scan mode 0–2 (byte 7 bits 6:4), point error (byte 7 bit 7, not decoded yet), scan point (byte 14) |
