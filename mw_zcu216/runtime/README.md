# Runtime app for the ZCU216 radar (first pieces)

The goal: our own runtime on the board, driven from a Python remote app over 1GbE, in place of MATLAB. This folder
holds its pieces as they are built and tested. Python, standard library unless stated; the board has Python 3.7.

| File | What | Checked by |
|---|---|---|
| `frame_header.py` | Frame header FH 4.2 of the window_if output stage: version 1 (8 words) and version 2 (10 words, gain control). Skips by the header's own length (byte 6), so a later, longer header (e.g. the proposed v3 with Cal_Id) still parses; "RSNP" snapshot headers raise `SnapshotHeader` | `test_frame_header.py`: 33 checks, on Windows Python 3.11 and the board's Python 3.7.6 (image root file system under qemu) |
| `make_fh_vectors.m` | Test vectors from the implementation's own encoder: `header_words` of `mimo_ofdm_radar/test_script/test_readout_w6.m` (ofdm_radar-impl_simhdl-dsp_radar, branch fast_el_scan), copied as it is into a temporary folder and called with 4 cases (v1 and v2, clamps, flags, gains) | MATLAB R2021a; writes `testvec/` (same bytes on a second run) |

Header layout: bytes 0–63 in `mimo_ofdm_radar/docs/window_if_output_stage.html`, bytes 64–79 in
`window_if_gain_control_hw.html` chapter 7 (implementation repository). Bytes 0–3 magic "RHDR", **4–5 version
(u16)**, 6 length in words, **7 flags** (b1 first frame, b2 last frame of the capture, b3 frames dropped before).

    python test_frame_header.py
    matlab -batch "make_fh_vectors"            % only when the header changes; then commit testvec/

## Planned (not built)

| Feature | Reference | Depends on |
|---|---|---|
| Capture loop: IIO/DMA blocks of at least one frame each, several queued; frames split by the header | DMA rules R1–R5 (implementation repo `docs/window_if_system_sim.html` ch. 5); frame size = header + cells | a window_if bitstream on the board |
| Rx gain loop (G7) | architecture repo `docs/gain_and_level_control.html` ch. 5, `sim/sim_gain_control.py` `loop_step`; replay test `results/gain_control/rx.json` | G4 readback (Gain_RdSel / Gain_Seq), header v2 |
| Array calibration from the RD map | architecture repo `docs/array_calibration.html` ch. 4, `sim/sim_array_cal.m` | capture loop; the host math (PR-RDC functions, MATLAB) ported to Python and checked against MATLAB vectors; fixed MTS (W5) so the PL holds over power cycles |
| Board discovery, SSH, bitstream programming | `../cnx_sdcard/host/find_zcu216.py`, `../latency_kit/zcu216_link.py`, `../latency_kit/program_fpga.py` | in use |
