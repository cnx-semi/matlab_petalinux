# Loading table (D39): how the runtime loads it, and the command for the host

**Status 2026-12-24: registers and commands agreed. Nothing is built or tested.** Master of the registers:
architecture repository, `docs/subcarrier_loading.html` chapter 7 (1de9615); if this file differs, the master is right.
The commands
were checked by the host session (2026-12-24); its changes are in.

## Registers, as the runtime uses them

Busy = a capture runs (until the receiver pipeline is empty; a scan from its start to its end), or is armed for the
outside trigger, or the start delay runs. Everything else is idle. Idle: both copies are free, also after a reset.
Busy: only the copy that is neither in use nor wanted is free.

Load one copy:

1. Read `Load_Status` (x3F0). If bit 8 (table write refused) is still set and the radar is idle, clear it with
   `Stat_Clear` (x148), the only thing that clears bits 8 to 12. Not during a capture: it also clears the gain and
   clipping counters, so read those first.
2. Write 0 to `Load_Data` (x3C8). It stores nothing, but makes sure that the next word is a change of the register.
3. Write `Load_Cfg` and `Load_Num` of this copy. They come into force with the word of bin 511.
4. Write bins 0 to 511 in this order, one word each, all to x3C8.
5. Compare `Load_Sum` (x3F8) with the own sum, and look at bit 8. The sum is valid at most 8 clocks (33 ns) after the
   last write.
6. Wrong sum or a new refusal: repeat all steps, always the whole copy, never a single word. A refused word marks the
   copy as broken; only an accepted bin 0 starts a new attempt. This needs no `Stat_Clear`, so it works during a capture.

Change to it: write `Load_Select` (x3D0), then wait until bit 0 = wanted copy **and** bit 1 = 0. Idle: at once. Busy: at
the next frame start.

Sum, 16 bits per copy: bin 0 clears it, then for each word: rotate left by 1, add bits 15:0, add bits 27:16.

Before all this: `Design_Id` (x3F4) must have 0xD5 in its upper 8 bits. Images before D39 return 0: no loading table.

A capture that starts with an incomplete or never loaded copy has loading number 0xFFFFFFFF in its header and sets bit 12
of `Load_Status`. Such frames must not be used as if the table were known.

`Load_Mode` (x3CC, table on or off) is held for a capture: on and off only between captures, a change of the copy also
inside one.

## Transmitter stop (same package)

`Tx_StopMode` (x3FC), held for a capture. 0 = as today: the TX sends until the DMA has read out the last frame, so a slow PC
keeps the band busy. 1 = the TX stops when the last frame is stored. The runtime writes 0 unless the host asks for 1 in its
register set. 1 becomes the normal value only after a test on the board.

## Commands

The host names a table by its loading number. Which of the two copies holds it is the runtime's business.

    {"cmd": "load_table", "number": 17, "window": [512 values 0..32767], "loaded": [512 x 0/1],
     "owner": [512 x 0..3] or null, "rotation": "none" | "symbol" | "frame"}
      -> {"counters_cleared": false}
    {"cmd": "select_table", "number": 17}        0 = off, full band with the built-in window
      -> {"pending": false}

**load_table**
- Arrays in the order of the bins, 0 = centre of the band, plain JSON (largest line 6.8 kB, measured by the host session).
  `owner` null = owners as without the table. An array that is not exactly 512 long, or a value that is not a whole number
  in range, gives `bad_table`.
- `number` 1 to 4294967294; 0 and 4294967295 give `bad_table`. The host makes it from the content (CRC-32). The runtime does
  not recalculate it. Same number and same content as a complete copy: ok, nothing is written. Same number, other content:
  `bad_table`.
- Answers after the sum was checked. It never replaces the copy that is in use or wanted, and does not select.
- `counters_cleared` true: `Stat_Clear` was needed (bit 8 was set, radar idle), so the gain and clipping counters started
  again. The runtime does it only then.

**select_table**
- Idle: answers when the change has happened, `pending` false.
- Busy (also a paused scan): answers at once, `pending` true. When it has happened, the event
  `{"event": "table_selected", "number": 17, "frame": n or null}`; `frame` null = not known, or the capture ended first and
  the change was made in idle. The header of each frame is the truth, not the answer or the event.
- While one change is pending, another `select_table` or a `load_table` gives `table_busy`.
- Table on or off (from or to 0) while busy: `busy`. Another number of loaded subcarriers while busy: `bad_table`.
- The selection stays after a capture, until another `select_table`, a set-up, a restart or a new `service_id`.

**Lost tables.** After a set-up, a restart, or a new `service_id` alone, no table counts as loaded; the host sends them again.
A runtime that starts and finds the radar idle writes `Load_Mode` 0 first, so an old table never stays on unnoticed.

**Status and hello**
- `status.loading`: `{"in_use": number or 0, "wanted": number or 0, "loaded": [numbers of the complete copies]}`.
- `hello.design.loading_table`: true or false, from `Design_Id`; false while no image is set up.

**Protected registers.** `write_register` and `write_set` refuse with `bad_register`: `Load_Data`, `Load_Mode`, `Load_Select`,
`Load_Cfg0/1`, `Load_Num0/1` and `Tx_SignSeed`. Reading is allowed.

**Checked at every start.** `start_capture` and `start_pass` give `bad_table` if the selected table has `rotation` `symbol` and
`Acc_Num` is not a multiple of 4, or if its copy is not complete.

**Errors:** `bad_table`, `table_busy` (no free copy, or a change is pending), `busy` (radar in use), `table_check_failed`,
`unknown_table`, `not_supported` (image without D39), and `no_control`, `setup_running`, `no_setup` as for the registers.

## Sign seed (agreed with architecture and host, 2026-12-24)

Optional field `sign_seed` in `start_capture` and `start_pass`: missing or 0 = the generator of today; `"auto"` = the runtime makes it
from the board number and the capture number; a number 1 to 2147483647 = exactly this one, for repeatable tests. The answer
carries the `sign_seed` used; the host stores it with the recording.

Rules for `"auto"`:
- The board number is the device DNA of the FPGA, which is different in every chip. Never the MAC address or a number from a
  settings file: these can be defaults or copies. If the DNA cannot be read, or is all zeros or all ones, the start is
  refused with `no_board_number`; no default takes its place.
- Seed = bits 30..0 of a hash (CRC-32) over DNA and capture number; if they are 0, it is 1. Bit 31 is always 0, the generator does
  not use it.
- After a restart the capture numbers, and so the seeds, come again. That is accepted: only different boards must differ.

## Open

- How the runtime reads the DNA on this Linux image: to be shown at the first login on the board.
- A change that is pending when a capture ends is taken over in idle: confirmed by the architecture session from the source
  of the blocks, not yet tested in the whole model.
- How long one load takes is not measured.
