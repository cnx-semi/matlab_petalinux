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
                         the old fixed address 192.168.1.101; a DHCP lease that comes later replaces it.
cnx/boot_log.txt         One line per boot from each script above: which rftool runs, eth0 address and MAC,
                         and the DHCP leases.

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
server) the board has 192.168.1.101 about 10 to 15 s after the network starts, as before.
MATLAB scripts that use 192.168.1.101 need the new address when the board is on a DHCP network.

To undo
-------
rftool:  delete init.d/S10cnx_rftool.sh (or cnx/rftool). The MathWorks rftool runs at the next boot.
DHCP:    copy cnx/interfaces.static to /interfaces (the SD card root) and delete init.d/S20cnx_net.sh.
