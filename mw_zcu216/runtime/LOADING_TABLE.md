# Loading table (D39): how the runtime loads it, and the command for the host

**Status 2026-12-24: draft. Nothing is built.** The register list belongs to the architecture (D39); Implementation has
confirmed the sequence as design, not tested. The host session has not seen the commands below yet.

## Registers, as the runtime uses them

Busy = a capture runs (until the receiver pipeline is empty; a scan from its start to its end), or is armed for the
outside trigger, or the start delay runs. Everything else is idle. Idle: both copies are free, also after a reset. Busy: only the copy that is neither in use nor wanted is free.

Load one copy:

1. Read `Load_Status` (x3F0). If bit 8 (table write refused) is still set and the radar is idle, clear it with
   `Stat_Clear` (x148), the only thing that clears bits 8 to 12. Not during a capture: it also clears the gain and
   clipping counters, so read those first.
2. Write 0 to `Load_Data` (x3C8). It stores nothing, but makes sure that the next word is a change of the register.
3. Write `Load_Cfg` and `Load_Num` of this copy. They come into force with the word of bin 511.
4. Write bins 0 to 511 in this order, one word each, all to x3C8.
5. Compare `Load_Sum` (x3F8) with the own sum, and look at bit 8. The sum is valid at most 8 clocks (33 ns) after the
   last write.
6. Wrong sum or a new refusal: repeat all steps, always the whole copy, never a single word.

Change to it: write `Load_Select` (x3D0), then wait until bit 0 = wanted copy **and** bit 1 = 0. Idle: at once. Busy: at
the next frame start.

Sum, 16 bits per copy: bin 0 clears it, then for each word: rotate left by 1, add bits 15:0, add bits 27:16.

Before all this: `Design_Id` (x3F4) must have 0xD5 in its upper 8 bits. Images before D39 return 0: no loading table.

Proposed, not decided: a capture that starts with an incomplete or never loaded copy has loading number 0xFFFFFFFF in its
header and sets bit 12.

## Proposed commands

The host names a table by its loading number. Which of the two copies holds it is the runtime's business.

    {"cmd": "load_table", "number": 17, "window": [512 values 0..32767], "loaded": [512 x 0/1],
     "owner": [512 x 0..3] or null, "rotation": "none" | "symbol" | "frame"}
    {"cmd": "select_table", "number": 17}        0 = off, full band with the built-in window

- The arrays are in the order of the bins, 0 = centre of the band. `owner` null = owners as without the table.
- `number` 1 to 4294967294 (4294967295 may become the mark for an incomplete table), new for every new content. The frame header (bytes 104-107) carries it in every frame.
- `load_table` answers after the sum was checked. It replaces the copy that is not in use. It does not select it.
- `select_table` answers when the change has happened.
- After every set-up and restart both tables are gone; the host loads them again.
- Errors: `bad_table`, `table_busy` (no free copy), `table_check_failed`, `unknown_table`, `not_supported` (image without D39),
  and `no_control`, `setup_running`, `no_setup` as for the registers.

## Open

- Architecture: loading number 0xFFFFFFFF and bit 12 for an incomplete copy.
- Implementation: a copy with a refused word ignores its bin 511; does the next bin 0 end that state without `Stat_Clear`?
  Needed for a repeat during a capture.
- Host: agree the commands. How long one load takes is not measured.
