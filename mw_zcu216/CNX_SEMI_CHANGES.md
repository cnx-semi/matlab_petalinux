# CNX Semi changes (R2021a image)

This branch (`cnx/r2021a-mts-fixed-latency` of cnx-semi/matlab_petalinux) starts from commit `03ccc91`
(2021-05-21), the source of the MathWorks ZCU216 image `zcu216_sdcard_zynqrf_2021-05-21` used with MATLAB R2021a
(PetaLinux 2020.2, Linux 5.4). It adds the changes below to that image. The same rftool change for the PetaLinux
2023.1 tree (MATLAB R2026a/b) is on branch `cnx/mts-fixed-latency`.

Two ways to put them on a board:

- **SD card only (in use, no PetaLinux build):** [`cnx_sdcard/`](cnx_sdcard/README.md) builds rftool alone for the
  MathWorks image and adds files to its SD card: the rebuilt rftool replaces the built-in one at boot, and eth0
  uses DHCP. The MathWorks `BOOT.BIN`, kernel and root file system stay as they are.
- **Full image:** `petalinux-build` of this tree (see Building below); not done.

## Fixed MTS latency

MATLAB's `soc.RFDataConverter` (`enableMTS`) synchronizes the tiles through rftool with
`MultiConverter_Sync <Type> -1 <Tiles>`, and at boot `mw-rf-init` replays the same commands from
`/mnt/hdlcoder_rd/RF_Init.cfg`. A target latency of -1 tells the RFdc driver to align the tiles to the largest
latency it measures at this start-up, so the latency from the DAC to the ADC changes with every power cycle, and
the radar's PL latency has to be found again after each start-up.

rftool now takes a fixed target from the SD card instead of -1 (`files/mts_target.c` in
`project-spec/meta-user/recipes-apps/rftool`, called from `MultiConverter_Sync` in `files/rfdc_functions_w.c`):

- `/mnt/mts_target.txt` (`/mnt` is the FAT partition of the SD card, so it can be edited on a PC): a line
  `ADC <latency>` or `DAC <latency>` replaces a requested target of -1 for that converter type. A request of 0 or
  more is used as it is. The file shipped with the image has no active line, so nothing changes until a value is
  written.
- `/mnt/mts_log.txt`: rftool appends one line per synchronization: time, boot id, type, tiles, requested and used
  target, driver status, the measured latency and the offset of the 4 tiles, and the marker delay.
- The driver's status goes back to MATLAB as before: a target below the measured latency makes the command fail
  (and shows as a non-zero status in the log).

To choose the targets: start the board several times (power cycles) with no target set and run the usual MATLAB
setup with `enableMTS` each time. Take the largest latency in the log for each type, add a small margin, and
write `ADC <value>` and `DAC <value>` into `mts_target.txt`. After that every start-up, at boot and from MATLAB,
has the same latency; check it with a few more power cycles (same PL latency, status 0 in the log). The
environment variables `RFTOOL_MTS_TARGET_FILE` and `RFTOOL_MTS_LOG_FILE` change the two paths.

Tested on a PC (x86 gcc, `-Wall -Wextra -Werror`): the target file parser, and the edited `MultiConverter_Sync`
compiled against stub RFdc types with a fake driver (target reaches the driver, explicit requests kept, a
too-small target fails, one log line per call). Built for the board by `cnx_sdcard/build_rftool.sh` against the
image's own libraries; the unit test `cnx_sdcard/test/test_mts_target.c` passes on aarch64 with the image's C
library (21 checks, including a UTF-8 BOM and CRLF line ends from Windows editors). The log is written with
`fsync`, so a power cycle right after a synchronization keeps its line. Not yet tested on the board.

## DHCP (SD card only)

The image copies `/mnt/interfaces` to `/etc/network/interfaces` at boot. `cnx_sdcard/sdcard/interfaces` asks for
eth0 by DHCP (busybox udhcpc, `-b`: keeps asking in the background) and sends the host name `zcu216-radar`;
`init.d/S20cnx_net.sh` gives eth0 a fallback address when no DHCP server has answered by S97 (about 10 to 15 s
after the network starts), and a lease that comes later removes that address. The fallback is the one in
`cnx/fallback_ip.txt` (the install writes the card's previous fixed address there, so MATLAB scripts that use it
keep working on a direct cable), else the MathWorks 192.168.1.101/24. Tested offline with the image's own boot
scripts and busybox (`cnx_sdcard/test/bootsim.sh`, 36 checks with the SSH key and user tests below). The device tree on the SD card
has the generic Xilinx MAC 00:0a:35:00:22:01, but the image's U-Boot (2020.01, built 2021-05-21) has the EEPROM
path: `/chosen/xlnx,eeprom` points to `eeprom@54` behind `i2c-mux@74`, and U-Boot writes its `ethaddr` into the
kernel's device tree at boot (alias `ethernet0`). So each board most likely gets its own MAC from its EEPROM; read
`/sys/class/net/eth0/address` on the board (also logged in `cnx/boot_log.txt`) before making a DHCP reservation.
If it shows the generic MAC, two boards on one network would clash and the MAC must be set per board.

## SSH key for host tools (SD card only)

The Python host tools (bitstream programming, board logs) use OpenSSH with a key instead of MATLAB's root password.
The root file system is in RAM, so `init.d/S30cnx_sshkey.sh` adds the keys of `cnx/authorized_keys` to
`/home/root/.ssh/authorized_keys` at every boot (CR removed, no duplicates, `.ssh` 700, the file 600). The image's
dropbear 2019.78 accepts `ecdsa-sha2-nistp256` and `ssh-rsa` (SHA-1 only) keys, not ed25519, so the host key is
ECDSA P-256. Its host keys are made again at every boot, so the host tools do not check them (lab network only).
Tested offline (bootsim test 7) and with a real login from Windows OpenSSH 9.5 to the image's dropbear running in a
chroot of the image under qemu, including scp (SFTP, the image's `sftp-server`) and the image's `mw_setboot`.
Correction (2026-12-11): that test started dropbear with `-R` (host keys made as needed, ECDSA included). The image
starts it with `-r dropbear_rsa_host_key` only, and dropbear 2019.78 signs that key with `ssh-rsa` (SHA-1), which
OpenSSH 8.8 and newer refuse by default. The host tools now pass `HostKeyAlgorithms=+ssh-rsa`; tested again with
dropbear started as the image does (Windows OpenSSH 9.5, Git Bash OpenSSH 8.8, the Python tools incl. scp).

## Login users (SD card only)

`init.d/S35cnx_users.sh` makes a login user for each folder `cnx/users/<name>/` on the card at every boot (the root
file system is in RAM): useradd with its own group, home `/home/<name>` (the folder's contents copied there,
`.ssh/authorized_keys` with the user's public keys), shell `/bin/sh`. The password field is set to `*`: key login
only. It is never left empty, because the image's dropbear runs with `-B` (blank passwords allowed); `!` would not
lock the account either, since this dropbear lets a `!` account log in with a key (tested). Bad names and system
users (uid below 1000) are skipped. Tested offline (bootsim test 8) and with logins to the image's dropbear.
The script sets PATH itself: `useradd` is in `/usr/sbin`, which a command over SSH lacks (dropbear gives
`PATH=/usr/bin:/bin`; at boot rcS sets `/sbin:/bin:/usr/sbin:/usr/bin`). So a new user's folder copied to the card
over SSH is applied without a reboot by `sh /mnt/init.d/S35cnx_users.sh start` (found 2026-12-12 when testing
that step: "useradd failed" before the fix).

## Building

The tree builds with PetaLinux 2020.2 (the version of this image; check UG1144 v2020.2 for the supported host
systems). From `mw_zcu216`:

    source <petalinux_2020.2_dir>/settings.sh
    petalinux-build
    ./mw_package_binaries.sh

`mw_package_binaries.sh` makes `BOOT.BIN` and the SD card zip `zcu216_sdcard_zynqrf_<date>.zip`, now with
`mts_target.txt`. Copy the zip's files to the SD card as for the MathWorks image.

Risks of a 2020.2 build today: the kernel comes from `github.com/mathworks/xilinx-linux` (reference
`mathworks_psp_rfsoc_5.4_R21.0.0`, branch `psp-next`), and the sstate and download mirrors of
`petalinux.xilinx.com` for 2020 may be slow or gone, which makes a first build long.
