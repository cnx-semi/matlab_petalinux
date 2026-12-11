# ZCU216 loopback latency kit (W5: fixed MTS latency, then the same from Python)

This kit measures the DAC -> ADC delay of every loop on the XM650 loopback card, using the DataLogging capture
design. The aims are:

1. Show that it stays the same over re-syncs and power cycles once the MTS target is fixed (CNX rftool,
   `../cnx_sdcard`).
2. Show that Python alone (no MATLAB) does the same: RFDC/MTS over rftool, captures over iiod, and bitstream
   programming over SSH.

What each phase does, its pass criteria and the file list are in [`PLAN.md`](PLAN.md). The loopback card is
described in [`../hw_ref/XM650_loopback_card.md`](../hw_ref/XM650_loopback_card.md).

## Needs

- **MATLAB R2021a** with the SoC Blockset support package for Xilinx RFSoC, and the DataLogging project
  `ofdm_radar-adi_rffe_38ghz_if32` with lib-prime-radar. Set `OFDM_RADAR_REPO` if the project is not in
  `C:\Work\PrimeRadar\GitHub`. This is needed for `loopback_latency_run.m`.
- **Python 3** with numpy, for the `.py` tools. Nothing else needs installing: libiio 0.21 and its Python binding
  are taken from MATLAB's support package. Set `MATLAB_SPKG` if it is not in
  `C:\ProgramData\MATLAB\SupportPackages\R2021a`.
- **OpenSSH client** (Windows' own) and the key `%USERPROFILE%\.ssh\zcu216_cnx_ecdsa`. Its public half must be
  on the SD card (`cnx/authorized_keys`), for `program_fpga.py` and the board logs.

## Offline checks (no board)

    python loopback_latency.py --selftest
    python test_offline.py                                     # 30 checks, incl. bit-exact vectors from MATLAB
    python loopback_latency_run.py --dryrun [--dryrun-inverted] --outdir <tmp>

and in MATLAB:

    loopback_latency_run('Mode','dryrun')

A plain MATLAB dry run (no `MixerGHz`, not inverted) writes `testvec/` and `platform_params.json` again.

## On the board

See `PLAN.md`. Every board action (SSH, runs, power cycles, reprogramming) is agreed with the user first.
Results go to `runs\latency_log.csv` (MATLAB and Python rows together) and are summarised by
`python latency_report.py`.
