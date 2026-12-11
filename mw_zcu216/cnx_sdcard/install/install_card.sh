#!/bin/bash
# Back up the board's SD card, then add the CNX files (Git Bash on Windows).
#
#   CNX_PKG=<package folder> ./install_card.sh <drive letter>      e.g. CNX_PKG=~/cnx_pkg/sdcard ./install_card.sh d
#   (or a folder instead of the drive letter, for a test)
#
# CNX_PKG: the SD card files built by ../build_rftool.sh (its <out>/sdcard folder). Put the host PC's public key in
# $CNX_PKG/cnx/authorized_keys first if the Python host tools should log in with it (ECDSA P-256 or RSA; never commit
# it). Login users besides root: $CNX_PKG/cnx/users/<name>/.ssh/authorized_keys (see init.d/S35cnx_users.sh).
# CARD_BACKUP=<dir> sets where the backup goes (default: ./card_backup_<date> in the current folder).
#
# What it does:
# 1. Backs up every file of the card and checks the backup (md5); stops if they differ.
# 2. rftool with the fixed MTS target (no target yet, so it behaves as the MathWorks rftool), DHCP, the SSH key,
#    the users of cnx/users/ (copied over what is on the card; users removed from the package stay on the card).
#    The card's previous 'interfaces' is kept as cnx/interfaces.card_original if it is not the MathWorks one, and its
#    fixed eth0 address becomes the fallback (cnx/fallback_ip.txt), so MATLAB's address still works when no DHCP
#    answer comes. A second run leaves cnx/interfaces.card_original and cnx/fallback_ip.txt as they are; an
#    mts_target.txt already on the card is kept.
# 3. Checks the installed files against the package, and every other file against the backup.
set -e
case "$1" in /*) D=$1 ;; ?) D=/${1,,} ;; *) echo "usage: CNX_PKG=<package folder> $0 <drive letter>"; exit 2 ;; esac
P=${CNX_PKG:?set CNX_PKG to the SD card package folder (build_rftool.sh output: <out>/sdcard)}
B=${CARD_BACKUP:-$PWD/card_backup_$(date +%Y%m%d_%H%M)}
[ -f $D/BOOT.BIN ] || { echo "no BOOT.BIN on $D: not the board's card?"; exit 1; }
[ -f $P/cnx/rftool ] && [ -f $P/interfaces ] || { echo "$P is not an SD card package (no cnx/rftool or interfaces)"; exit 1; }
KEY=; [ -f $P/cnx/authorized_keys ] && KEY=$P/cnx/authorized_keys

static_cidr() {  # $1 = interfaces file: eth0's fixed address as A.B.C.D/prefix, or nothing
    tr -d '\r' < "$1" | awk '
        $1 == "iface" { eth0 = ($2 == "eth0" && $4 == "static") }
        eth0 && $1 == "address" { a = $2 }
        eth0 && $1 == "netmask" { m = $2 }
        END {
            if (a == "") exit
            if (a ~ /\//) { print a; exit }
            p = 24
            if (split(m, o, ".") == 4) { p = 0; for (i = 1; i <= 4; i++) { x = o[i] + 0; while (x > 0) { p += x % 2; x = int(x / 2) } } }
            print a "/" p
        }'
}
md5list() { (cd "$1" && find . -path "./System Volume Information" -prune -o -type f -print0 | xargs -0 md5sum) | sed 's/ \*\./  ./' | sort -k2; }

echo "=== backup of the card to $B"
mkdir -p $B
(cd $D && find . -path "./System Volume Information" -prune -o -type f -print) | while read f; do
  mkdir -p "$B/$(dirname "$f")"; cp -p "$D/$f" "$B/$f"; done
md5list $D > $B.md5
md5list $B | diff -q - $B.md5 >/dev/null && echo "backup verified: $(wc -l < $B.md5) files" || { echo "BACKUP DIFFERS from the card: stop"; exit 1; }

echo "=== install"
mkdir -p $D/init.d $D/cnx
cp $P/init.d/*.sh $D/init.d/
cp $P/cnx/rftool $P/cnx/rftool.md5 $P/cnx/README.txt $P/cnx/interfaces.static $D/cnx/
if [ -n "$KEY" ]; then cp $KEY $D/cnx/; else echo "no cnx/authorized_keys in the package: no SSH key installed"; fi
if [ -d $P/cnx/users ]; then cp -r $P/cnx/users $D/cnx/; echo "users: $(ls $P/cnx/users | tr '\n' ' ')"; fi
if [ -f $D/mts_target.txt ]; then echo "mts_target.txt already on the card: kept"; else cp $P/mts_target.txt $D/; fi
if [ -f $D/interfaces ] && cmp -s $D/interfaces $P/interfaces; then
  echo "interfaces: the DHCP version is already on the card (installed before): kept"
else
  if [ -f $D/interfaces ] && ! cmp -s $D/interfaces $P/cnx/interfaces.static; then
    if [ -f $D/cnx/interfaces.card_original ]; then echo "cnx/interfaces.card_original already there: kept"
    else cp $D/interfaces $D/cnx/interfaces.card_original; echo "card's own interfaces differs from MathWorks: kept as cnx/interfaces.card_original"; fi
  fi
  fb=$([ -f $D/interfaces ] && static_cidr $D/interfaces || true)
  if [ -n "$fb" ]; then
    if [ -f $D/cnx/fallback_ip.txt ]; then echo "cnx/fallback_ip.txt already there: kept"
    else
      printf '# Fallback address for /mnt/init.d/S20cnx_net.sh when no DHCP answer comes: the fixed eth0 address\n# this card had before DHCP was installed.\n%s\n' "$fb" > $D/cnx/fallback_ip.txt
      echo "fallback address $fb (the card's fixed address) written to cnx/fallback_ip.txt"
    fi
  else
    echo "the card's interfaces has no fixed eth0 address: the fallback stays 192.168.1.101/24"
  fi
  cp $P/interfaces $D/interfaces; echo "interfaces: DHCP version installed"
fi

echo "=== verify on the card"
(cd $D/cnx && md5sum -c rftool.md5)
CHECK="$(for s in $P/init.d/*.sh; do echo -n "$D/init.d/$(basename $s) "; done)$D/interfaces"
[ -n "$KEY" ] && CHECK="$CHECK $D/cnx/authorized_keys"
for f in $CHECK; do
  g=$P/init.d/$(basename $f); [ $(basename $f) = interfaces ] && g=$P/interfaces; [ $(basename $f) = authorized_keys ] && g=$KEY
  cmp -s $f $g && echo "same as package: $(basename $f)" || echo "DIFFERS from package: $f"
  grep -q $'\r' $f && echo "CR in $f!"; done
if [ -d $P/cnx/users ]; then
  diff -r -q $P/cnx/users $D/cnx/users | grep -v "^Only in $D" && echo "cnx/users DIFFERS from package" || echo "same as package: cnx/users ($(ls $P/cnx/users | tr '\n' ' '))"
fi
[ -f $D/cnx/fallback_ip.txt ] && echo "cnx/fallback_ip.txt: $(grep -v '^#' $D/cnx/fallback_ip.txt)"
grep -E "^[[:space:]]*(ADC|DAC)" $D/mts_target.txt && echo "ACTIVE TARGET LINE PRESENT in mts_target.txt" || echo "mts_target.txt: no active target line"
OURS="  \./(init\.d|cnx)/|  \./(mts_target\.txt|interfaces)$"
NOW=$(md5list $D | grep -v -E "$OURS" || true)
if [ -z "$NOW" ]; then
  echo "CARD NOT READABLE during the check (removed or re-detected?): check it again with a second run"
elif diff <(echo "$NOW") <(grep -v -E "$OURS" $B.md5); then
  echo "all other files unchanged (names and md5)"
else
  echo "OTHER FILES CHANGED (see above)"
fi
sync
