CNX Semi additions to the SD card of the MathWorks ZCU216 image zcu216_sdcard_zynqrf_2021-05-21 (MATLAB R2021a)
==============================================================================================================

Source: github.com/cnx-semi/matlab_petalinux, branch cnx/r2021a-mts-fixed-latency, folder mw_zcu216/cnx_sdcard.
Nothing in the image (BOOT.BIN, Image, rootfs, system.bit) changes. The board runs these files from the SD
card at boot (/mnt is the SD card's FAT partition). Each feature can be removed on its own.

Files
-----
init.d/S10cnx_rftool.sh  At boot, replaces /usr/bin/rftool (in RAM) by cnx/rftool before rftool starts.
cnx/rftool, rftool.md5   rftool of the image, rebuilt from its source with one change: a fixed MTS target.
mts_target.txt           The fixed targets: lines "ADC <latency>" and "DAC <latency>". With no such line
                         (as delivered) rftool behaves as the MathWorks one (target -1).
mts_log.txt              Written by rftool: one line per MTS synchronization (at boot from RF_Init.cfg, and
                         every enableMTS from MATLAB): time, boot id, type, tiles, requested and used target,
                         driver status, latency and offset of the 4 tiles, marker delay.
interfaces               eth0 by DHCP (the MathWorks file is cnx/interfaces.static).
init.d/S20cnx_net.sh     After the network starts: if eth0 has no address (no DHCP server answered), it gets
                         a fallback fixed address; a DHCP lease that comes later replaces it.
cnx/fallback_ip.txt      The fallback address, e.g. 192.168.1.100/24 (the install writes the card's previous
                         fixed address here). Without this file: 192.168.1.101/24, the MathWorks address.
init.d/S30cnx_sshkey.sh  At boot, adds the keys of cnx/authorized_keys to root's SSH keys (in RAM), so that
cnx/authorized_keys      the Python host tools log in without a password. The image's dropbear takes
                         ecdsa-sha2-nistp256 and ssh-rsa keys (not ed25519). Password login is unchanged.
init.d/S35cnx_users.sh   At boot, makes a login user for each folder cnx/users/<name>/ (key login only, no
cnx/users/<name>/        password) and copies the folder into /home/<name>: put the user's public key in
                         cnx/users/<name>/.ssh/authorized_keys. See "Users" below.
cnx/boot_log.txt         One line per boot from each script above: which rftool runs, eth0 address and MAC,
                         the DHCP leases, the number of SSH keys, the users made.

Fixed MTS latency
-----------------
1. With no target in mts_target.txt, power-cycle the board 5 or more times and run the usual MATLAB setup each
   time. mts_log.txt then holds the latency rftool measured at every synchronization.
2. For each type take the largest latency in the log, add a small margin, and write it in mts_target.txt, e.g.
       ADC 1234
       DAC 567
3. Power-cycle 5 or more times again: every line must show the same target, status 0x0 and the same
   latency on all 4 tiles; the PL latency from the coupling peak must be the same every time.
A target below the measured latency makes the synchronization fail: the status in the log is not 0x0 and
MATLAB's enableMTS reports the failure.

DHCP
----
The board asks for an address by DHCP and sends the host name zcu216-radar. To find its address: give the
board's MAC (in cnx/boot_log.txt, line "eth0 ...") a fixed lease in the DHCP server (best), or look for
zcu216-radar in the router's client list, or run host/find_zcu216.py (matlab_petalinux, mw_zcu216/cnx_sdcard)
on a PC in the same network, or read cnx/boot_log.txt. On a direct cable to a PC (no DHCP
server) the board has its fallback address (cnx/fallback_ip.txt, else 192.168.1.101) about 10 to 15 s after
the network starts. MATLAB keeps working unchanged when the DHCP server gives the board the address MATLAB uses
(a fixed lease for the board's MAC); otherwise MATLAB needs the new address.

SSH from a PC
-------------
The board's dropbear (2019.78) has only an RSA host key and signs it with ssh-rsa (SHA-1). OpenSSH 8.8 and newer
(Windows 10/11, Git Bash, Linux) refuse that unless allowed: "no matching host key type found. Their offer:
ssh-rsa". Its host key is also new at every boot. An entry in the PC's ~/.ssh/config (Windows:
%USERPROFILE%\.ssh\config), with the board's fixed DHCP lease address:
    Host zcu216-radar
      HostName 192.168.1.100
      IdentityFile ~/.ssh/zcu216_cnx_ecdsa
      HostKeyAlgorithms +ssh-rsa
      StrictHostKeyChecking no
      UserKnownHostsFile /dev/null    (also on Windows; NUL would be a real file for Git Bash's ssh)
Then: ssh root@zcu216-radar, ssh <user>@zcu216-radar, scp file root@zcu216-radar:/tmp/

Users
-----
For each folder cnx/users/<name>/ (name: a-z, 0-9, _ and -, starting with a letter or _; not a system user
such as root), S35cnx_users.sh makes the user <name> at every boot, with its own group, home /home/<name> and
shell /bin/sh, and copies the folder's contents into the home. cnx/users/<name>/.ssh/authorized_keys holds the
public keys that may log in (one per line, as cnx/authorized_keys). There is no password login for these users.
- The home is in RAM: files made there on the board are gone after power off. Files to keep go in
  cnx/users/<name>/ on the card (they are copied into the home at every boot).
- To apply a change without a reboot, as root: sh /mnt/init.d/S35cnx_users.sh start (users) or
  sh /mnt/init.d/S30cnx_sshkey.sh start (root's keys). Both may be run again at any time.
- The image has no sudo. Root is reached with su (root's password) or by logging in as root with root's key.
- Programs of a user can reach the radar hardware without root through the services that run as root: iiod
  (libiio context ip:127.0.0.1) and rftool (127.0.0.1, ports 8081/8082; rftool serves one client at a time).

To undo
-------
rftool:  delete init.d/S10cnx_rftool.sh (or cnx/rftool). The MathWorks rftool runs at the next boot.
DHCP:    copy cnx/interfaces.static (or cnx/interfaces.card_original, the card's own file before the install)
         to /interfaces (the SD card root) and delete init.d/S20cnx_net.sh.
SSH key: delete init.d/S30cnx_sshkey.sh or cnx/authorized_keys.
Users:   delete init.d/S35cnx_users.sh, or a user's folder in cnx/users/.
