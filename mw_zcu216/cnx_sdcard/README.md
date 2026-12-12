# SD card additions for the MathWorks R2021a ZCU216 image (no PetaLinux build)

For the image `zcu216_sdcard_zynqrf_2021-05-21` (MATLAB R2021a, PetaLinux 2020.2). The board runs these
files from its SD card; the image itself is unchanged. What the board does with them, and how to undo each one, is
in [`sdcard/cnx/README.txt`](sdcard/cnx/README.txt), which is copied to the card.

| Feature | Files on the card | How |
|---|---|---|
| Fixed MTS latency, MTS log | `init.d/S10cnx_rftool.sh`, `cnx/rftool`, `cnx/rftool.md5`, `mts_target.txt` | At boot (S97 `user_init`, before S99 `sdinit` starts rftool) the script copies `cnx/rftool` over `/usr/bin/rftool` in the RAM root file system, if its md5 matches. This rftool is the image's own, rebuilt from `../project-spec/meta-user/recipes-apps/rftool/files` with the fixed-target change (`mts_target.c`, see `../CNX_SEMI_CHANGES.md`) |
| DHCP | `interfaces`, `init.d/S20cnx_net.sh`, `cnx/interfaces.static` | `interfaces` (copied to `/etc/network/interfaces` at S38) asks for DHCP with `udhcpc_opts -b` and sends the host name `zcu216-radar`. If eth0 has no address at S97, the script gives it a fallback address: `cnx/fallback_ip.txt` if present (the install writes the card's previous fixed address there), else 192.168.1.101/24; a lease that comes later removes it |
| SSH key for host tools | `init.d/S30cnx_sshkey.sh`, `cnx/authorized_keys` | At boot the script adds the keys of `cnx/authorized_keys` (the host PC's public key; not in this repo) to `/home/root/.ssh/authorized_keys` in the RAM root file system, so Python tools on the PC use ssh/scp without a password. The image's dropbear 2019.78 takes `ecdsa-sha2-nistp256` and `ssh-rsa`, not ed25519; its host keys are new at every boot |
| Login users | `init.d/S35cnx_users.sh`, `cnx/users/<name>/` | At boot the script makes a user for each folder `cnx/users/<name>/` (useradd; password field `*`: key login only), and copies the folder into `/home/<name>`; `.ssh/authorized_keys` there holds the user's public keys (not in this repo). Bad names and system users (uid below 1000) are skipped |
| Boot log | `cnx/boot_log.txt` (written by the board) | Which rftool runs, eth0 address and MAC, DHCP leases, SSH keys, users, one line each with the boot id |

## Build

On Ubuntu 20.04 (WSL is fine), with `gcc-aarch64-linux-gnu qemu-user cmake git unzip cpio` installed:

    ./build_rftool.sh ~/cnx_rftool_r2021a                # SD card files in ~/cnx_rftool_r2021a/sdcard
    sudo ./test/bootsim.sh ~/cnx_rftool_r2021a           # needs qemu-user-static as well

`build_rftool.sh` takes the root file system out of the MathWorks zip (`IMAGE_ZIP`, default the R2021a
support package folder seen from WSL), fetches the 2020.2 sources of the RFdc and rfclk drivers and libmetal
(tag `xilinx-v2020.2`, headers only), and builds rftool with the flags of a PetaLinux target build, linked
against the image's own `librfdc.so.1`, `librfclk.so.1` and `libmetal.so.0`. It then checks:

- same shared libraries as the image's rftool, no glibc symbol newer than the image's 2.30, and every symbol
  resolved by the image's dynamic loader (under qemu);
- the unit test `test/test_mts_target.c` (21 checks: target file parsing, including a UTF-8 BOM and CRLF from
  Windows editors, and the log line), on x86 with `-Werror` and on aarch64 with the image's C library.

`test/bootsim.sh` runs the image's own boot scripts and busybox (aarch64 under qemu) in chroots of its root
file system, in two network namespaces joined by a veth pair, with the image's `udhcpd` as the DHCP server:
DHCP at boot, no DHCP server at boot (fallback, then a late lease), md5 mismatch, no rftool on the card, the
MathWorks static `interfaces`, a fallback address from `cnx/fallback_ip.txt` (with a UTF-8 BOM, a comment and
CRLF), the SSH keys (CRLF, a key twice, the permissions dropbear wants), and the users of `cnx/users/`, also run by hand with an SSH session's PATH (36 checks).

SSH from a PC: the board's dropbear 2019.78 starts with an RSA host key only (`/etc/init.d/dropbear`, `-r`) and
signs it with `ssh-rsa` (SHA-1), which OpenSSH 8.8 and newer refuse by default ("no matching host key type found.
Their offer: ssh-rsa"). Clients need `HostKeyAlgorithms +ssh-rsa`; the PC entry is in `sdcard/cnx/README.txt`
("SSH from a PC"). Tested with the image's dropbear started that way (chroot under qemu, after S30 and S35): Windows
OpenSSH 9.5 and Git Bash OpenSSH 8.8 log in as root and as a `cnx/users` user, the Python host tools
(`../latency_kit/zcu216_link.py`) run commands and scp both ways; without the option the login fails.

Check of the method: rftool rebuilt the same way from the unchanged source (`03ccc91`) has the same 151 imported
symbols as the image's rftool and differs in size by 24 bytes (compiler 9.4 instead of 9.2); its strings differ
only in the build path and compiler tag.

## Find the board on a DHCP network

From a PC on the same network (Wi-Fi to the same router is fine):

    python host/find_zcu216.py            # or: python host/find_zcu216.py 192.168.1.0/24

It asks the router's DNS for `zcu216-radar`, then looks for hosts with SSH (22) and the IIO daemon (30431) open,
or a Xilinx MAC (00:0a:35). It never connects to rftool's ports 8081/8082 (rftool serves one client). Best: give
the board's MAC a fixed lease in the router; with 192.168.1.101 nothing changes for MATLAB.

## Install on the SD card

With the card in a Windows PC (Git Bash), drive letter `d` for example:

    install/inspect_card.sh d                                   # read only: image vs the MathWorks zip, network, design
    CNX_PKG=<out>/sdcard install/install_card.sh d              # backup (checked), install, check every file

Put the host PC's public key in `<out>/sdcard/cnx/authorized_keys` first if the Python host tools should log in with
it (not in this repo). `install_card.sh` first backs up every file of the card and checks the backup. It keeps an
`mts_target.txt` that is already there, and keeps the card's own `interfaces` as `cnx/interfaces.card_original`.
The card's fixed address becomes the fallback (`cnx/fallback_ip.txt`). Afterwards it checks the installed files
against the package, and every other file against the backup. A second run changes nothing. Tested on copies of a
real card (first run, second run, no key), and used on the lab card on 2026-12-11.

By hand: copy the contents of the output folder to the root of the SD card (the FAT partition, `/mnt` on the board),
next to `BOOT.BIN`. Do not overwrite an `mts_target.txt` that already holds chosen targets.
