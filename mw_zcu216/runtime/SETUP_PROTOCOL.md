# Board set-up over the control connection: clock, converters, MTS

**Draft 6, 2026-12-23, draft 2 reviewed by the host software session; for step 2, after the bring-up (`BRINGUP.md`). Nothing of this is built, and nothing has run on a board.** The user decided the split: the host
sends high-level commands, the runtime on the board does the work. This file is the only definition of the set-up
commands. All other messages, and the connection itself (JSON lines, `id`, control, errors), are in `docs/PROTOCOL.md`
of the host software; that file links here.

## Who does what

| Host (PC) | Runtime (board) |
|---|---|
| Shows the profiles, lets the user choose one | Keeps the profile files on the SD card |
| Sends `apply_profile`, shows the steps | CLK104, lock check, FPGA image, converters, MTS, checks, in the right order |
| Writes its radar registers after every set-up | Refuses radar commands while there is no valid set-up |
| Takes the sample clock from the board | Reports sample clock, lock, MTS result, latencies |

The host has no clock, converter or MTS code, and does not talk to rftool.

## Profile

One named unit, so that its parts cannot be mixed: CLK104 register table, FPGA image and its device tree, converter
rates / decimation / interpolation / mixer frequencies, MTS latency targets. The host sees only the summary below.

| Profile | REFCLK | SYSREF | ADC / DAC (MSPS) | `sample_clock_hz` | State |
|---|---|---|---|---|---|
| `245.76` | 245.76 MHz | 7.68 MHz | 2457.6 / 4915.2 | 491520000 | first one to build |
| `250` | 250 MHz | 7.8125 MHz | 2500 / 5000 | 500000000 | idea: needs its own FPGA image and a board test |

`sample_clock_hz` is the rate of the complex samples (ADC rate / decimation 5), an integer. It is also the unit of the
time field in the frame header.

## Commands

| Command | Fields | Answer |
|---|---|---|
| `list_profiles` | | `active` (name or null), `startup` (name or null), `profiles`: list of {`name`, `text`, `sample_clock_hz`, `usable`, `why`, `reboot`, `image`} |
| `apply_profile` | `name`, `redo`: `needed` (default) or `all`, `startup`: bool (default false) | `setup_id`, `steps` (names in order), `reboot` |

- `list_profiles` needs no control. `why` says why a profile is not usable (for example a missing file). `reboot` is true
  if applying it now would restart the board.
- `usable` means only: all files are there and the settings are complete. It does not say that the image works with the host
  software; the host checks that after the set-up. An image on the SD card without a profile is not listed, because its
  clock and converter settings are not known.
- `image`: {`file`, `sha256` of the image file, `build`}. `build` is the register `IPCore_Timestamp` (yymmddHHMM). It can
  be read only from a running image, so it is null until this file has run once on this board. The hash names the file
  that was selected; for the running image `build` is the direct evidence.
- `apply_profile` needs control and state `idle` or `no_setup`. The answer comes at once; progress and result are events.
- `redo: needed` keeps the clock and the FPGA image if this profile already runs, and does converters and MTS only.
  `all` does every step.
- `startup: true` makes it the profile the runtime applies by itself at power-up. It is saved only after success.
- There is no cancel. If the host or the control is lost, the runtime finishes the set-up.

Errors: `busy` (radar or stage in use), `no_control`, `unknown_profile`, `not_usable`, `not_at_bottom`.

While the set-up runs or is not valid, the runtime refuses `start_pass`, `start_capture`, `go_bottom`, `write_set`,
`write_register` and `read_registers`, with `setup_running` or `no_setup`. Reason for the registers: their bus clock comes
from the CLK104 (`HDL_IP_0/AXI4_ACLK` on `clk_wiz_0`), so an access without that clock could hang the processor.

## Events

    {"event": "setup_step", "setup_id": 5, "profile": "245.76", "step": "clock", "n": 2, "of": 6}
    {"event": "setup_done", "setup_id": 5, "profile": "245.76", "ok": true, "setup": {...}}
    {"event": "setup_done", "setup_id": 5, "profile": "245.76", "ok": false, "failed_step": "clock",
     "error": {"code": "clock_not_locked", "text": "The clock card did not lock. ..."}, "setup": {...}}

| Step | What | Error codes |
|---|---|---|
| `stop` | radar and stage idle, DMA stopped, data connection closed | `not_idle` |
| `image` | only if the FPGA image differs: files checked and selected, board restarts | `image_failed` |
| `clock` | CLK104 programmed, lock read back | `clock_missing`, `clock_not_locked` |
| `converters` | tiles started with the profile's rates and mixers | `converter_failed` |
| `align` | MTS for ADC and DAC with the profile's targets | `align_failed` (MTS status not 0), `latency_wrong` (not the target) |
| `check` | the bus clock runs, the radar IP answers with the expected version | `radar_not_answering` |
| `warm_up` (on hold, rule 10) | only after a power-up, a new image or a reset of the IP (so also a new clock): one short capture without motor movement, thrown away | `no_frames` |

`steps` lists only the steps that will be done.

## Status

`status` gets the state values `setup` and `no_setup`, and one new object; `hello` carries it too, inside its `status`:

    "setup": {"valid": true, "profile": "245.76", "setup_id": 5, "sample_clock_hz": 491520000,
              "clock_locked": true, "step": null, "error": null,
              "alignment": {"id": "...", "count": 12, "status": "ok",
                            "latency": {"adc": [t0, t1, t2, t3], "dac": [t0, t1, t2, t3]}}}

- After a failure: `valid` false, `profile` null, `sample_clock_hz` null, `error` = {`step`, `code`, `text`}.
- `clock_locked` is read again regularly. If the lock is lost, a capture ends with an error and `valid` becomes false.
- `setup_id` and `count` are kept on the SD card and only go up, also over a restart.
- `hello.alignment` stays as the host has it now, as a copy; its `latency` becomes the object with `adc` and `dac`.

## Rules for both sides

1. **Calibration.** Every accepted `apply_profile` gives a new `alignment.id`, also if it fails half way. The host then
   treats the calibration as not valid. (Once W5 has shown the same latency at every power-up this may be relaxed.)
2. **Registers.** After every `setup_done`, and after every new `boot_id`, the radar registers are unknown. The host
   writes its whole set again before a start.
3. **Stage.** Follows the master, `docs/host_software_architecture.html` 7.5 in the architecture repository. User's rule
   (2026-12-23): the stage is always put at the bottom before the board starts, and the first move after a start is up.
   - `apply_profile` that restarts the board or changes the clock is refused with `not_at_bottom` unless the user has
     confirmed the bottom since the last restart and the stage is still there. The profile that the board applies by
     itself at power-up is not concerned: nothing has moved.
   - A restart, a new image or a new clock loses the encoder count. After each of them `stage.confirmed` is false, always,
     and nothing moves until the user confirms the bottom. The runtime never takes the bottom as confirmed by itself.
   - The last position stored on the SD card is only shown, never used to move.
   - `confirm_end` takes `bottom` or `unknown` only, and works in `no_setup` too: a first image needs a confirmed bottom.
   - After a power cut the user sets the stage to the bottom by hand, connects the board and starts the host software
     again. There is no recovery by software.
   - With `redo: needed` and the profile already running, clock and image are untouched and the count should survive (to
     be shown on the board).
   - **No stage fitted** (first loopback test, user 2026-12-25; master 7.5, 6dafb30). Only a setting on the SD card, written on
     purpose, says so. Missing, damaged or unreadable setting = stage fitted, full rule. With it: `status.stage` = null, no
     bottom question, stage commands and scans refused with `no_stage`, `Scan_Mode` stays 0, and no motor register is ever written.
     Normal captures work. The recording stores "no stage"; the encoder value is not a height. The setting changes only
     while no capture runs and counts after a restart of the runtime. Back to "stage fitted": bottom question first.
     `status` always has the field `stage`, null or the object: the host takes a missing field as an error. Refused with
     `no_stage`: `start_pass`, `pause`, `continue`, `go_bottom`, `finish_without_recording`, `confirm_end`.
     To test: a damaged file, and that no motor register is written.
4. **Restart.** If `reboot` is true the control and data connections drop. The host reconnects for up to 5 minutes and
   finds the state in `status.setup`: still `setup`, or the result. `setup_done` may have been missed, so the status
   counts, not the event. Control must be taken again; `boot_id` and `service_id` are new.
5. **Sample clock.** The host uses `setup.sample_clock_hz` for range, speed, time and data rate, also if its board entry
   says something else, and stores it in every recording. No constant 491.52e6 on either side.
6. **Power-up.** The runtime applies the start-up profile by itself. A host that connects early sees state `setup`.
7. **Control during a set-up.** `hello`, `status`, `list_profiles`, `take_control`, `release_control` and `keep_alive` are
   answered. The 10 s limit applies as always; losing the control does not stop the set-up.
8. **Data connection.** The step `stop` closes it. The host may open it again when the state is `idle` or
   `no_setup` (changed in draft 4: the connection test comes before the set-up). The runtime refuses it only in `setup`. A lost control connection alone does not make the
   runtime close the data connection.
9. **Register map.** `hello.register_map` is the one of the running image; it is null in `setup` and `no_setup`.
10. **Warm-up capture** (architecture FH 4.4, 31f255f). **ON HOLD 2026-12-23: the chip shall fill its range table before the first trigger instead (user's wish, RTL not built).**
    Do not build it unless that falls back. The first capture after a reset sends its first word 2.13 instead
    of 1.13 frame times after the trigger, because the chip first fills its range bitmap. The runtime makes this capture
    itself, scan mode 0, no motor command, with its own register set. No event, nothing on the data connection. It uses
    up a `capture_number`: the host takes the number from the answer to its start command and never assumes 1.
11. **Header always on.** `write_set` and `write_register` refuse `Out_HeaderEn` = 0 (`bad_register`): the
    data connection is split into packets by the headers, and without them there is no end record.

## Open points

- **First loopback test.** The card is the XM650 (user, 2026-12-25: no RF connectors), see `../hw_ref/XM650_loopback_card.md`.
  It passes 4.4-5.0 GHz. So there is a second profile `loopback`, as `245.76` but with the mixers at 4.65 GHz (agreed with the
  architecture session, 2026-12-25; the user left it to the sessions). Files in `profiles/`, steps in `LOOPBACK_TEST.md`. Not tried on a board.
- Only if rule 10 comes back: the warm-up capture transmits. Can it run with the Tx muted, or at the lowest gain? Until known: antennas or loads on.
- Restart time and the 5 minutes: to be measured. (`latency_kit/program_fpga.py` waits up to 300 s.)
- Loading an image without a restart is not planned: on this Linux image U-Boot loads the image with its device tree.
- rftool programs the CLK104 at its own start. The runtime must either replace rftool or be its only client.
