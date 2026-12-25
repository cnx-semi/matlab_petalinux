# Bring-up on the board's Linux, without MATLAB and host software

The user's order (2026-12-23): **step 1** the board works from its own Linux; **step 2** the host software sends
high-level commands (`SETUP_PROTOCOL.md`). This page is step 1. Tested offline only (fake rftool, the board's Python
3.7.6 under qemu); nothing below has run on the board yet.

At power-up the image already does the set-up by itself: rftool programs the CLK104 (245.76 / 7.68 MHz), then
`mw-rf-init` sends `/mnt/hdlcoder_rd/RF_Init.cfg` (made by MATLAB with the bitstream) to rftool.
`board_setup.py` shows what came out of it and repeats parts of it.

| Stage | On the board | Good when |
|---|---|---|
| 1 Look | `python3 board_setup.py status` (reads only) | clocks 245.76 / 7.68 MHz, PLL2 locked, tiles ready, no errors in the boot log |
| 2 Align | `python3 board_setup.py align --count 5` | status 0, one result in 5 runs. Changes the converters: radar stopped |
| 3 Fix the latency | `/mnt/mts_target.txt` with `ADC <n>` and `DAC <n>`; n = largest latency seen + margin | after 5 power cycles the same latency, status 0 |
| 4 Loopback | `../latency_kit` from the PC (XM650 card) | the same DAC to ADC delay after every power cycle |
| 5 Radar capture | `LOOPBACK_TEST.md` C to E: radar image, `radar_runtime.py` on the board, `loopback_checks.py` from the PC. Needs the radar image, which does not exist yet | the nine checks |

`python3 board_setup.py run FILE` sends a file in the form of `RF_Init.cfg`, stops at the first error, then shows the
status. A design without that file needs its own list of commands: record one with `../latency_kit/rftool_proxy.py`.
The generator in MATLAB R2021a (`CreateRfCfg.m`) writes `SetExtParentclk 0 2` for MTS designs; the clock library of
this image has presets 0 and 1 only, so rftool must refuse that line. The clock then stays at preset 0, which is right.

Copy the tool (the root file system is in RAM, so to the SD card if it shall stay):

    scp board_setup.py root@zcu216-radar:/tmp/
    ssh root@zcu216-radar python3 /tmp/board_setup.py status

Stay at 245.76 MHz for step 1. 250 MHz needs its own bitstream.
