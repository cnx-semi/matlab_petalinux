# Loading table (D39): how the runtime loads it, and the command for the host

**Status 2026-12-24: registers agreed, commands a draft. Nothing is built or tested.** Master of the registers:
architecture repository, `docs/subcarrier_loading.html` chapter 7 (1de9615); if this file differs, the master is right.
The host session has not seen the commands below yet.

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

## Proposed commands

The host names a table by its loading number. Which of the two copies holds it is the runtime's business.

    {"cmd": "load_table", "number": 17, "window": [512 values 0..32767], "loaded": [512 x 0/1],
     "owner": [512 x 0..3] or null, "rotation": "none" | "symbol" | "frame"}
    {"cmd": "select_table", "number": 17}        0 = off, full band with the built-in window

- The arrays are in the order of the bins, 0 = centre of the band. `owner` null = owners as without the table.
- `number` 1 to 4294967294, new for every new content; 0 and 4294967295 (0xFFFFFFFF, incomplete copy) are refused with
  `bad_table`. The frame header (bytes 104-107) carries it in every frame.
- Refused as well: a table with another number of loaded subcarriers than the one in use, if it is selected during a
  capture (the gains are held); `rotation` `symbol` with an `Acc_Num` that is not a multiple of 4.
- `load_table` answers after the sum was checked. It replaces the copy that is not in use. It does not select it.
- `select_table` answers when the change has happened. Switching the table on or off during a capture gives `busy`.
- After every set-up and restart both tables are gone; the host loads them again.
- Errors: `bad_table`, `table_busy` (no free copy), `table_check_failed`, `unknown_table`, `not_supported` (image without D39),
  and `no_control`, `setup_running`, `no_setup` as for the registers.

## Open

- Host: agree the commands. How long one load takes is not measured.
