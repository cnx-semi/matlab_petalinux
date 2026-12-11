#!/bin/bash
# Read-only look at the board's SD card (Git Bash on Windows): $1 = drive letter, e.g. d (or a folder, for a test).
# Compares the image files with the MathWorks R2021a zip (mathworks_zip_md5.txt next to this script) and shows the
# boot settings, the network setup, the reference design and its MTS lines, and any CNX files already there.
case "$1" in /*) D=$1 ;; ?) D=/${1,,} ;; *) echo "usage: $0 <drive letter>"; exit 2 ;; esac
Z=${ZIP_MD5:-$(dirname "$0")/mathworks_zip_md5.txt}
echo "=== files on $D (top level and folders)"
find $D -maxdepth 3 \( -path "$D/System Volume Information" -prune \) -o -type f -printf '%10s  %TY-%Tm-%Td %TH:%TM  %P\n' 2>/dev/null | sort -k4 | head -80
echo "=== image files vs the MathWorks zip (2021-05-21)"
while read sum name; do
  if [ -f "$D/$name" ]; then
    s=$(md5sum "$D/$name" | cut -d' ' -f1); [ "$s" = "$sum" ] && r="same" || r="DIFFERENT ($s)"
  else r="not on card"; fi
  printf '  %-24s %s\n' "$name" "$r"
done < $Z
echo "=== boot.scr: which ramdisk / dtb / bitstream names"
strings -n 4 $D/boot.scr 2>/dev/null | grep -o -E "(uramdisk|rootfs)[^ ;]*|devicetree[^ ;]*|system[^ ;]*\.bit|hdlcoder_rd[^ ;]*|fdt_image=[^ ;]*|bitstream_image=[^ ;]*|initrd_image=[^ ;]*" | sort -u | head
[ -f $D/uEnv.txt ] && { echo "=== uEnv.txt"; cat $D/uEnv.txt; }
echo "=== interfaces"; cat $D/interfaces 2>/dev/null
for f in hdlcoder_rd/rdname.conf hdlcoder_rd/init.sh; do [ -f $D/$f ] && { echo "=== $f"; cat $D/$f; }; done
echo "=== RF_Init.cfg: MTS-related lines"
grep -n -i -E "MultiConverter|MTS|Sysref|PAUSE" $D/hdlcoder_rd/RF_Init.cfg 2>/dev/null | head -40
echo "=== rf_init.log (last 15 lines)"; tail -15 $D/rf_init.log 2>/dev/null
for f in mts_target.txt mts_log.txt init.d cnx; do [ -e $D/$f ] && echo "already present: $f"; done
echo "=== free space"; df -h $D | tail -1
