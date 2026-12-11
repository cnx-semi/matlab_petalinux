# W5 loopback latency experiment: plan and what is ready (2026-12-11)

Goal: show that the ZCU216 converter latency is fixed (same MTS tile latencies with status 0, same DAC -> ADC
delay) over re-syncs and power cycles, measured in a controlled loopback with the DataLogging capture design.
Then do the same from Python without MATLAB. If both hold, the host side is good enough for the runtime work.

Everything below is in this folder (`matlab_petalinux/mw_zcu216/latency_kit/`) unless a path says otherwise. Run
outputs go to `runs\` here (not in git). SD card backups and the package with this PC's key stay outside git.
Nothing in `ofdm_radar-adi_rffe_38ghz_if32` or `lib-prime-radar` was edited: the scripts call their functions.

## What you do

1. **SD card into this PC.** I run `../cnx_sdcard/install/inspect_card.sh <letter>` (read only), then
   `CNX_PKG=<package> ../cnx_sdcard/install/install_card.sh <letter>`. It backs up the whole card to
   `card_backup_<date>` and checks the backup. **Done 2026-12-11 19:24**: backups in
   `%TEMP%\wif_work\mts\routeB\card_backup_20261211_1920` (original) and `_1923`.
   It then adds:
   - the fixed-target rftool (no target yet, so it behaves as MathWorks' until step 3);
   - DHCP, with the card's current fixed address kept as the fallback;
   - the SSH key for the Python tools.
   Nothing else on the card changes, and the script checks that.
2. **Board.** Put the card back, cable eth0 to the Wi-Fi router, fit the loopback card, then power on.
   - **Router (recommended):** give the board's MAC a fixed DHCP lease at **192.168.1.100**. That is
     `GC.fpga_ip_addr` in the DataLogging project, so MATLAB needs no change.
   - The MAC is in `cnx/boot_log.txt` after the first boot, or I find it with `host/find_zcu216.py`.
   - Without a reservation, every script takes the address as an option (`'IP'` / `--ip`).
3. **Loopback card: HW-RFMC-XM650** (your schematic, read 2026-12-11). Notes and the full table are in
   `matlab_petalinux/mw_zcu216/hw_ref/XM650_loopback_card.md`.
   - **Fixed pairs.** DAC tile 228+t ch c loops to ADC tile 227-t ch (c+2) mod 4. The design drives DAC idx 0-7
     (tiles 228/229) and records ADC idx 8-15 (tiles 226/227), so all 8 of its loops are on the card. DAC positions
     1..8 reach ADC positions **7, 8, 5, 6, 3, 4, 1, 2**. Both scripts check this ("XM650 ok"), and so does the report.
   - **Band.** The card's filters and baluns pass only **4.4-5.0 GHz** (N79), but the radar IF is 3.35 GHz. Each
     run is therefore done at two mixer frequencies:
     - 3.35 GHz, the radar's own setup: strongly attenuated, and the level is not known until the first capture;
     - **4.65 GHz** in band (`'MixerGHz', 4.65`): clean, high SNR.
     The converter latency does not depend on the mixer. The filters' delay does, so delays are compared only at
     the same mixer frequency (the report groups them).
   - **Spectrum check.** `setup_rfdc` picks Nyquist zones from RefClk/2 (122.88 MHz). At 3.35 GHz that gives the
     ADC an even setting, while the signal is in zone 3 (odd). At 4.65 GHz both converters get the parity of the
     signal's zone.
     - In the 2020.2 driver, `XRFdc_SetMixerSettings` (`xrfdc_mixer.c` 269-284) folds an NCO frequency that is
       outside ±Fs/2 and negates it when the zone setting is even. So at 3.35 GHz the zone setting picks the mixer
       sign on both converters.
     - Whether the result at 3.35 GHz is normal or inverted is **not predicted: it is measured**. The radar uses
       this same path (`run_ofdm_radar_hw` -> `reconfig_rfdc` -> `APP.RFDC.hw_setup` -> `setup_rfdc`) and its
       captures process correctly, so whatever orientation it gets is the one its processing expects.
     - Every capture is estimated both as recorded and conjugated, and the result is logged as
       `spectrum normal | inverted`. The proxy recording also shows the order in which MATLAB sends
       `SetNyquistZone` and `SetMixerSettings`: the driver reads the zone when the mixer is set.
     - **Nothing in the radar's setup is changed on the strength of this.** A finding goes to the architecture,
       DataLogging and implementation sessions and to you. Any change is agreed first and checked against a known
       radar capture.
4. **Approvals.** I ask before each board action:
   - SSH to the board;
   - every MATLAB or Python run (they use rftool and iiod);
   - each power cycle, which you do by hand;
   - the reprogramming test, which reboots the board.

## Phases

**Phase 0: SD card (about 10 min).**
- Inspect: which bitstream the card boots (`hdlcoder_rd`, `uboot.env`), RD name, the MTS lines in
  `RF_Init.cfg`, any old `mts_log.txt`.
- Install. Eject when I say it is safe.

**Phase 1: board on the network, read only (about 15 min).**
- `python C:\Work\PrimeRadar\GitHub\matlab_petalinux\mw_zcu216\cnx_sdcard\host\find_zcu216.py`, or the router's
  client list.
- Key-based SSH: read `/mnt/cnx/boot_log.txt`. It should show rftool from the SD card (md5), the DHCP lease and
  the MAC, and the SSH key line.
- Read `/mnt/mts_log.txt`, which holds the boot-time MTS from `RF_Init.cfg`.
- `python loopback_latency_run.py --ip <ip> --describe`: the board's IIO devices. Confirms the names
  `mwipcore0:mmwr0`, `mmrd0`, `mm2s0` and `s2mm0` that the Python port looks for.

**Phase 2: MATLAB, target -1 (tracker 5.5).** In MATLAB R2021a, `cd` to the latency folder:
```matlab
R = loopback_latency_run('Label','pc01_t-1','Syncs',1,'Captures',1);                    % first look at 3.35 GHz: level, spectrum
R = loopback_latency_run('Label','pc01_t-1','Syncs',5,'Captures',2,'MixerGHz',4.65);    % re-syncs within one boot, in band
R = loopback_latency_run('Label','pc01_t-1','Syncs',3,'Captures',2);                    % the radar's 3.35 GHz, if usable
% power-cycle, then pc02_t-1 ... pc05_t-1 at both frequencies with 'Syncs',3
```
- A 3.35 GHz path is usable when every DAC position shows "XM650 ok" without "(no loopback?)", meaning SNR >= 20 dB
  and a lead of 10 dB or more over the next ADC. If not, raise `'Scale'` toward 0.95 (the radar's value). If it
  is still not usable, keep 4.65 GHz only: the MTS latency does not depend on the mixer.
- Once, with `python rftool_proxy.py <ip>` running, add `'RftoolIP','127.0.0.1'` to one run. That records
  every command MATLAB's `setup_rfdc` sends to rftool, for Python's `--rfdc-setup` in phase 4.
- `python latency_report.py --label-prefix pc`: the delays per alignment and per boot, and the MTS latencies. It
  gives one verdict per mixer frequency (`--mixer 4.65` for one only).
- Expected: the latency moves between power cycles, as the radar's PL latency did (123.16 / 125.24 / 125.42).
- Choose the targets: for each type, the largest latency in `/mnt/mts_log.txt` plus a margin. The margin is
  decided from the spread we see.

**Phase 3: MATLAB, fixed target (tracker 5.6).**
- Write `ADC <n>` and `DAC <n>` into `/mnt/mts_target.txt` (over SSH, after your OK).
- Power-cycle 5 or more times: `pf01_fixed` ... `pf05_fixed`, each `'Syncs',3,'Captures',2`.
- Pass: `latency_report.py --label-prefix pf` says **FIXED**. That means:
  - one MTS latency pair, with status 0x0 on every `mts_log.txt` line;
  - every DAC -> ADC delay the same: spread below 0.05 sample and the same integer part.

**Phase 4: the same from Python (tracker 5.7, runtime readiness).** Use Windows Python 3.11 with nothing to
install. libiio 0.21 and its Python binding come from MATLAB's support package.
1. `python loopback_latency_run.py --ip <ip> --label py_same --no-sync`, right after a MATLAB run in the same boot.
   Pass: the same delays as MATLAB within 0.01 sample (same alignment, other host software).
2. `--mts-only --syncs 5`, then `--rfdc-setup runs\rftool_<time>.jsonl --syncs 3` (MATLAB's own setup, replayed).
   The replay keeps the mixer frequency MATLAB used, so record one MATLAB run per frequency. After every sync,
   Python reads the mixer and Nyquist zone back from rftool (`GetMixerSettings` / `GetNyquistZone`) and prints them
   next to the zone the signal is in.
3. Two or three power cycles with Python only (no MATLAB at all). Pass: the latency fixed in phase 3.
4. Programming over 1GbE: `python program_fpga.py --ip <ip> --from-card-backup <card backup folder>`.
   - This reprograms the same DataLogging bitstream: copy, `mw_setboot`, reboot, wait, check.
   - Then step 1 again. Pass: the board comes back with the same design and the same fixed latency.

**Phase 5: write-up.**
- Tracker rows 5.5 / 5.6 / 5.7.
- The "tested on the board" notes in `matlab_petalinux` `CNX_SEMI_CHANGES.md`.
- `W5_HANDOFF.md`.
- Decide where the Python tools live. Proposal: `matlab_petalinux/mw_zcu216/cnx_sdcard/host/` now, the
  runtime app's repo later.

## Files

| file | what |
|---|---|
| `loopback_latency_run.m` | MATLAB experiment. One sync = `hw_interface.setup_rfdc` (as `reconfig_rfdc`); captures = `write_txsig_to_mem` + readback compare, `sig_record.repeat_transmit_record`, `read_rxsig_from_mem`; CSV + .mat. `'Mode','dryrun'` runs without a board |
| `loopback_latency_waveform.m`, `_bins.m`, `_estimate.m` | waveform (a Zadoff-Chu code per DAC position, flat band), estimator (integer peak + phase-slope fraction, gain, phase, SNR) |
| `loopback_latency.py` | the same waveform and estimator in numpy |
| `zcu216_link.py` | IIO (MATLAB's libiio 0.21: registers, MM2S/S2MM DMA), rftool client (8082 then 8081, one line per reply, MTS reply parsing), SSH/scp with the key |
| `zcu216_capture.py` | port of `MemCtrlInterface`, `MemCommonCtrlInterface`, `MemMuxInterface`, `write_txframe_to_mem`, `read_rxraw_from_mem`, `repeat_transmit_record` and the DMA packing |
| `loopback_latency_run.py` | Python experiment (`--rfdc-setup LOG`, `--mts-only`, `--no-sync`, `--dryrun`, `--describe`) |
| `rftool_proxy.py` | records MATLAB <-> rftool, for the replay |
| `program_fpga.py` | bitstream over 1GbE as MATLAB does it (`--from-card-backup`, `--no-reboot`, `--show`) |
| `latency_report.py` | FIXED / NOT FIXED summary of `runs/latency_log.csv` (MATLAB and Python rows together) |
| `test_offline.py` | offline tests (below) |
| `regmap_datalogging.json` | 84 registers from `+hwgen_interface/reg_setup.m` |
| `platform_params.json`, `testvec/` | numbers and bit-exact vectors exported by the MATLAB dry run |
| `../cnx_sdcard/install/` | `inspect_card.sh` (read only) and `install_card.sh` (backup, install, check every file) |
| SD card package | `../cnx_sdcard/build_rftool.sh` output (`<out>/sdcard`) plus `cnx/authorized_keys` (this PC's public key, not in git) |
| `%USERPROFILE%\.ssh\zcu216_cnx_ecdsa` | the key for the board (ECDSA P-256, no passphrase, lab use) |

## Checked offline (no board)

- MATLAB dry run (R2021a) of `loopback_latency_run.m`:
  - real `model_init` / `hw_interface_init`;
  - the real DMA packing functions in both directions: the RAM readback compare passes;
  - a modelled loopback with the XM650 pairing is measured exactly;
  - at 4.65 GHz and with an inverted spectrum, the Nyquist-zone note and the inversion are reported correctly.
- XM650 and spectrum (`test_offline.py`, 30 checks in all):
  - `xm650_adc_for_dac` matches sheets 5-6 for all 16 channels;
  - a -34 dB loopback is found with the spectrum normal and inverted (wrong choice about 30 dB lower), with a lead
    of 30 dB over the next ADC and delays within 0.0002 sample.
- Python against MATLAB, all bit-exact:
  - DMA words for TX and RX;
  - unpacking;
  - waveform + quantize (0 of 32768 samples differ);
  - estimator (identical to 1e-14).
- Python capture sequence on a behavioural model of the design (registers, RAM, DDR, loopback):
  - TX to RAM and back identical;
  - pairing and delays found (error < 0.0001 sample);
  - register order as MATLAB's.
- rftool client against a fake rftool:
  - data connection before command connection;
  - one reply per line;
  - errors raise;
  - `disconnect`.
- The proxy records and forwards.
- MATLAB's libiio 0.21 loads in Windows Python 3.11. An absent board fails cleanly in 5 s.
- SD card scripts:
  - boot simulation with the image's own init scripts and busybox: 27/27;
  - Windows OpenSSH 9.5 logs in to the image's dropbear (qemu chroot) with the key; scp works;
  - `program_fpga.py --no-reboot` ran the image's `mw_setboot`/`fw_setenv` there, and the files U-Boot would load
    have the right md5.
- The install script, on a fake card:
  - backup verified;
  - fallback taken from the card's fixed address;
  - a second run keeps `interfaces.card_original`;
  - a change to any other file is caught.

## Open points, to settle on the board

- IIO device names, and whether register addresses are offsets in the IP core. `--describe` shows the names, and
  the first `Idle` reads settle the addresses. If the IIO register path differs, the fallback is `devmem` over SSH.
- The address MATLAB's `fpga("Xilinx")` uses. It takes none itself and appears to use the one
  `check_connection` sets, which the script calls first.
- What MATLAB's `enableMTS` sends besides `MultiConverter_Sync`. The proxy log shows it; `--mts-only` sends only
  the two syncs.
- `rxframe_to_rawsample` uses `parfor`. The first MATLAB capture may start a parallel pool, which is slow once.
