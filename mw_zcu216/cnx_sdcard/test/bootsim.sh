#!/bin/bash
# Offline test of the SD card files (../sdcard, packaged by ../build_rftool.sh) with the image's own init
# scripts and busybox (aarch64 under qemu-user) in chroots of the image root file system, in network
# namespaces:  netns board: eth0 (veth)  <->  netns srv: srv0 192.168.77.1, the image's busybox udhcpd.
#
#   sudo test/bootsim.sh [work dir of build_rftool.sh] [SD card dir made by it]
#
# Needs root (namespaces, chroot), qemu-user-static and iproute2. Touches nothing outside <work dir>/bootsim
# and the two namespaces, which are removed at the end. Exit code = number of failed checks.
#
# Boot steps run, as on the board (/etc/rc5.d): S38 network_scripts (copies /mnt/interfaces),
# S39 hostname, S40 network (ifup -a), S97 user_init (sources /mnt/init.d/S??*.sh).
# Tests: 1 DHCP server present; 2 no server at boot (fallback address), server comes later (lease replaces
# the fallback); 3 rftool.md5 mismatch; 4 no rftool on the card; 5 MathWorks static interfaces file;
# 6 cnx/fallback_ip.txt names another fallback address; 7 cnx/authorized_keys installed for root (S30);
# 8 users from cnx/users/<name>/ (S35): made at boot, home copied, key login, bad and system names skipped.
set -u
W=${1:-$HOME/cnx_rftool_r2021a}
PKG=${2:-$W/sdcard}
T=$W/bootsim
INTERP=$(sed -n 's/^interpreter //p' /proc/sys/fs/binfmt_misc/qemu-aarch64)
QEMU_STATIC=/usr/bin/qemu-aarch64-static
PASS=0; FAIL=0
ok() { echo "PASS $*"; PASS=$((PASS + 1)); }
no() { echo "FAIL $*"; FAIL=$((FAIL + 1)); }
expect() { if eval "$2"; then ok "$1"; else no "$1"; fi; }

cleanup() {
    for p in $(ip netns pids board 2>/dev/null) $(ip netns pids srv 2>/dev/null); do kill $p 2>/dev/null; done
    sleep 1
    ip netns del board 2>/dev/null; ip netns del srv 2>/dev/null
    for r in board srv; do for m in proc sys dev tmp mnt; do umount -l $T/$r/$m 2>/dev/null; done; done
}

board_kill() {  # stop what an earlier test left running in the board netns (udhcpc)
    for p in $(ip netns pids board); do kill $p 2>/dev/null; done; sleep 1
    ip netns exec board ip addr flush dev eth0; ip netns exec board ip link set eth0 down
}

newroot() {  # $1 = board | srv: fresh copy of the image root file system (+ fresh SD card for board)
    [ "$1" = board ] && board_kill
    for m in proc sys dev tmp mnt; do umount -l $T/$1/$m 2>/dev/null; done
    rm -rf $T/$1; cp -a $W/rootfs $T/$1
    # owned by root as on the board (extracted as a user; the setuid busybox would otherwise run as uid 1000)
    chown -R -h 0:0 $T/$1
    mkdir -p $T/$1$(dirname $INTERP); cp $QEMU_STATIC $T/$1$INTERP
    if [ "$1" = board ]; then rm -rf $T/sd; mkdir -p $T/sd; cp -r $PKG/. $T/sd/; fi
}

# run a shell command in the board's chroot, in the board netns, with /proc /sys /dev /tmp and /mnt = $T/sd
board() {
    ip netns exec board unshare -m -u sh -c "
        mount -t proc proc $T/board/proc; mount -t sysfs sysfs $T/board/sys; mount --bind /dev $T/board/dev
        mount -t tmpfs tmpfs $T/board/tmp; mount --bind $T/sd $T/board/mnt
        chroot $T/board /bin/sh -c '$1'"
}

srv_start() {
    cat > $T/srv/etc/udhcpd.cnx.conf <<EOF
start 192.168.77.100
end 192.168.77.110
interface srv0
option subnet 255.255.255.0
option router 192.168.77.1
lease_file /var/udhcpd.leases
pidfile /var/udhcpd.pid
EOF
    touch $T/srv/var/udhcpd.leases
    ip netns exec srv chroot $T/srv /usr/sbin/udhcpd -f /etc/udhcpd.cnx.conf > $T/udhcpd.log 2>&1 &
    sleep 2
}
srv_stop() { for p in $(ip netns pids srv); do kill $p 2>/dev/null; done; sleep 1; }
eth0_ips() { ip netns exec board ip -4 -o addr show dev eth0 | awk '{print $4}' | tr '\n' ' '; }
boot_net() {  # the boot steps of the image that matter: S38 network_scripts, S39 hostname, S40 network, S97 user_init
    board '/etc/init.d/network_scripts start; /etc/init.d/hostname start; /etc/init.d/network start; /etc/init.d/user_init start' 2>&1 \
        | grep -v -E "^Unknown (host|target)" > $T/boot_$1.log
}

cleanup
mkdir -p $T
[ -x $QEMU_STATIC ] || { echo "needs qemu-user-static"; exit 1; }
ip netns add board; ip netns add srv
ip link add vb0 type veth peer name srv0
ip link set vb0 netns board; ip netns exec board ip link set vb0 name eth0; ip netns exec board ip link set lo up
ip link set srv0 netns srv; ip netns exec srv ip addr add 192.168.77.1/24 dev srv0; ip netns exec srv ip link set srv0 up
newroot srv
IMG_MD5=$(md5sum $W/rootfs/usr/bin/rftool | cut -d ' ' -f 1)
PKG_MD5=$(cut -d ' ' -f 1 $PKG/cnx/rftool.md5)

echo "=== test 1: DHCP server present"
newroot board; srv_start; boot_net 1
cat $T/boot_1.log | sed 's/^/    | /'
ips=$(eth0_ips)
expect "eth0 got a DHCP address ($ips)" '[[ "$ips" =~ 192\.168\.77\.1[01][0-9]/24 ]]'
expect "only one address on eth0" '[ $(echo $ips | wc -w) -eq 1 ]'
expect "/etc/network/interfaces is the SD card DHCP file" 'cmp -s $T/board/etc/network/interfaces $PKG/interfaces'
expect "/usr/bin/rftool = SD card rftool" '[ "$(md5sum $T/board/usr/bin/rftool | cut -d " " -f 1)" = "$PKG_MD5" ]'
expect "/usr/bin/rftool.mw = image rftool" '[ "$(md5sum $T/board/usr/bin/rftool.mw | cut -d " " -f 1)" = "$IMG_MD5" ]'
expect "rftool is executable" '[ -x $T/board/usr/bin/rftool ]'
expect "boot_log: rftool line" 'grep -q "boot .* rftool from the SD card, md5 $PKG_MD5" $T/sd/cnx/boot_log.txt'
expect "boot_log: eth0 address line" 'grep -q "eth0 address 192.168.77.1[01][0-9]/24, mac ..:..:..:..:..:.., hostname " $T/sd/cnx/boot_log.txt'
for p in $(ip netns pids srv); do kill -USR1 $p; done; sleep 1   # udhcpd writes its lease file on SIGUSR1
leases=$(ip netns exec srv chroot $T/srv /usr/bin/dumpleases -f /var/udhcpd.leases 2>&1)
echo "$leases" | sed 's/^/    leases| /'
expect "DHCP server saw host name zcu216-radar" 'echo "$leases" | grep -q zcu216-radar'
sed 's/^/    log| /' $T/sd/cnx/boot_log.txt

echo "=== test 2: no DHCP server at boot (fallback), server comes later"
srv_stop; for p in $(ip netns pids board); do kill $p; done; sleep 1
ip netns exec board ip addr flush dev eth0; ip netns exec board ip link set eth0 down
rm -f $T/srv/var/udhcpd.leases
newroot board; t0=$(date +%s); boot_net 2; t1=$(date +%s)
cat $T/boot_2.log | sed 's/^/    | /'
ips=$(eth0_ips)
echo "    boot steps took $((t1 - t0)) s"
expect "eth0 has the fallback 192.168.1.101/24 ($ips)" '[ "$ips" = "192.168.1.101/24 " ]'
expect "boot_log: fallback line" 'grep -q "eth0 no address (no DHCP answer yet): fallback 192.168.1.101" $T/sd/cnx/boot_log.txt'
expect "udhcpc still running in the background" '[ -n "$(ip netns pids board)" ]'
srv_start
for i in $(seq 1 60); do ips=$(eth0_ips); [[ "$ips" =~ 192\.168\.77 ]] && break; sleep 2; done
echo "    lease after starting the server: $((i * 2)) s"
expect "later lease replaced the fallback ($ips)" '[[ "$ips" =~ ^192\.168\.77\.1[01][0-9]/24\ $ ]]'
sleep 1
expect "boot_log: dhcp lease line" 'grep -q "dhcp lease eth0 192.168.77.1[01][0-9] router 192.168.77.1, fallback 192.168.1.101/24 removed" $T/sd/cnx/boot_log.txt'
sed 's/^/    log| /' $T/sd/cnx/boot_log.txt

echo "=== test 3: rftool.md5 does not match: built-in rftool kept"
newroot board; echo "00000000000000000000000000000000  rftool" > $T/sd/cnx/rftool.md5
board '/etc/init.d/user_init start' > $T/boot_3.log 2>&1
expect "/usr/bin/rftool = image rftool" '[ "$(md5sum $T/board/usr/bin/rftool | cut -d " " -f 1)" = "$IMG_MD5" ]'
expect "boot_log says so" 'grep -q "does not match rftool.md5: built-in rftool kept" $T/sd/cnx/boot_log.txt'

echo "=== test 4: no cnx/rftool on the card: nothing changes"
newroot board; rm $T/sd/cnx/rftool
board '/etc/init.d/user_init start' > $T/boot_4.log 2>&1
expect "/usr/bin/rftool = image rftool" '[ "$(md5sum $T/board/usr/bin/rftool | cut -d " " -f 1)" = "$IMG_MD5" ]'
expect "no rftool line in boot_log" '! grep -q rftool $T/sd/cnx/boot_log.txt 2>/dev/null'

echo "=== test 5: MathWorks static interfaces + both scripts: static address kept, no fallback"
for p in $(ip netns pids board); do kill $p; done; sleep 1
ip netns exec board ip addr flush dev eth0; ip netns exec board ip link set eth0 down
newroot board; cp $PKG/cnx/interfaces.static $T/sd/interfaces; boot_net 5
ips=$(eth0_ips)
expect "eth0 = 192.168.1.101/24 from the static file ($ips)" '[ "$ips" = "192.168.1.101/24 " ]'
expect "boot_log: address line (not fallback)" 'grep -q "eth0 address 192.168.1.101/24," $T/sd/cnx/boot_log.txt'

echo "=== test 6: no DHCP server, cnx/fallback_ip.txt (BOM, comment, CRLF) names 192.168.1.100/24"
srv_stop
newroot board; printf '\xEF\xBB\xBF# the card had 10.0.0.1/8 before\r\n192.168.1.100/24\r\n' > $T/sd/cnx/fallback_ip.txt; boot_net 6
ips=$(eth0_ips)
expect "eth0 has the fallback 192.168.1.100/24 ($ips)" '[ "$ips" = "192.168.1.100/24 " ]'
expect "boot_log: fallback line .100" 'grep -q "eth0 no address (no DHCP answer yet): fallback 192.168.1.100/24" $T/sd/cnx/boot_log.txt'
board_kill

echo "=== test 7: cnx/authorized_keys (CRLF, a key twice) installed for root, permissions as dropbear wants"
newroot board
K1="ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBtest1 pc1"
K2="ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQtest2 pc2"
printf '%s\r\n\r\n%s\r\n%s\r\n' "$K1" "$K2" "$K1" > $T/sd/cnx/authorized_keys
board '/etc/init.d/user_init start; /etc/init.d/user_init start' > $T/boot_7.log 2>&1   # twice: no duplicates
AK=$T/board/home/root/.ssh/authorized_keys
expect "authorized_keys has the 2 keys once each, no CR" '[ "$(cat $AK)" = "$(printf "%s\n%s" "$K1" "$K2")" ]'
expect "/home/root/.ssh is 700, authorized_keys 600" '[ "$(stat -c %a $T/board/home/root/.ssh) $(stat -c %a $AK)" = "700 600" ]'
expect "/home/root not writable by group or others" '[ $(( 0$(stat -c %a $T/board/home/root) & 022 )) -eq 0 ]'
expect "boot_log: ssh line" 'grep -q "ssh: 2 key(s) in /home/root/.ssh/authorized_keys" $T/sd/cnx/boot_log.txt'
newroot board; rm -f $T/sd/cnx/authorized_keys
board '/etc/init.d/user_init start' > $T/boot_7b.log 2>&1
expect "no cnx/authorized_keys: nothing installed" '[ ! -e $T/board/home/root/.ssh/authorized_keys ] && ! grep -q "ssh:" $T/sd/cnx/boot_log.txt 2>/dev/null'

echo "=== test 8: cnx/users/<name>/ (S35): user made, home copied, key login set up; bad and system names skipped"
newroot board; rm -rf $T/sd/cnx/users
mkdir -p $T/sd/cnx/users/alice/.ssh $T/sd/cnx/users/alice/app $T/sd/cnx/users/Bad.Name $T/sd/cnx/users/daemon/.ssh
printf '%s\r\n\r\n' "$K1" > $T/sd/cnx/users/alice/.ssh/authorized_keys
printf 'echo hello\n' > $T/sd/cnx/users/alice/app/run.sh
printf '%s\n' "$K1" > $T/sd/cnx/users/daemon/.ssh/authorized_keys
board '/etc/init.d/user_init start; /etc/init.d/user_init start' > $T/boot_8.log 2>&1   # twice: made once
PW=$(grep "^alice:" $T/board/etc/passwd); AU=$(echo "$PW" | cut -d: -f3); AH=$T/board/home/alice
echo "    passwd| $PW"
expect "alice in /etc/passwd once, uid >= 1000, /home/alice, /bin/sh" '[ $(grep -c "^alice:" $T/board/etc/passwd) -eq 1 ] && [ "${AU:-0}" -ge 1000 ] && [ "$(echo "$PW" | cut -d: -f6,7)" = "/home/alice:/bin/sh" ]'
expect "alice's password field is * (no password login)" '[ "$(grep "^alice:" $T/board/etc/shadow | cut -d: -f2)" = "*" ]'
expect "home copied: app/run.sh, the key without CR or empty lines" '[ -f $AH/app/run.sh ] && [ "$(cat $AH/.ssh/authorized_keys)" = "$K1" ]'
expect "everything in the home owned by alice" '[ -z "$(find $AH ! -uid $AU)" ]'
expect ".ssh 700, authorized_keys 600, home not writable by group or others" '[ "$(stat -c %a $AH/.ssh) $(stat -c %a $AH/.ssh/authorized_keys)" = "700 600" ] && [ $(( 0$(stat -c %a $AH) & 022 )) -eq 0 ]'
expect "Bad.Name not made, system user daemon not changed" '! grep -q -i "^bad" $T/board/etc/passwd && [ ! -e $T/board/usr/sbin/.ssh ]'
expect "boot_log: users line (new on the first run only)" 'grep -q "users: Bad.Name(bad name: skipped) alice(new, 1 key(s)) daemon(system user: skipped)" $T/sd/cnx/boot_log.txt && grep -q "users: Bad.Name(bad name: skipped) alice(1 key(s)) daemon" $T/sd/cnx/boot_log.txt'
mkdir -p $T/sd/cnx/users/carol/.ssh; printf '\n%s\r\n' "$K2" > $T/sd/cnx/users/carol/.ssh/authorized_keys
board 'PATH=/usr/bin:/bin /bin/sh /mnt/init.d/S35cnx_users.sh start' > $T/boot_8c.log 2>&1   # as over SSH, no reboot
expect "run by hand with an SSH session's PATH (/usr/bin:/bin): carol made" 'grep -q "^carol:" $T/board/etc/passwd && grep -q "carol(new, 1 key(s))" $T/sd/cnx/boot_log.txt && [ "$(cat $T/board/home/carol/.ssh/authorized_keys)" = "$K2" ]'
sed 's/^/    log| /' $T/sd/cnx/boot_log.txt
newroot board; rm -rf $T/sd/cnx/users
board '/etc/init.d/user_init start' > $T/boot_8b.log 2>&1
expect "no cnx/users: no user made, no users line" '! grep -q "^alice:" $T/board/etc/passwd && ! grep -q "users:" $T/sd/cnx/boot_log.txt 2>/dev/null'

cleanup
echo "=== $PASS passed, $FAIL failed"
exit $FAIL
