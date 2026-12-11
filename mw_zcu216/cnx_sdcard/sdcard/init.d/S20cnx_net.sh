# CNX Semi: eth0 by DHCP, with the old fixed address as a fallback. See /mnt/cnx/README.txt.
#
# /etc/init.d/user_init (S97) sources this file with $1 = start, after /etc/init.d/network (S40) has run
# ifup with /etc/network/interfaces (copied from /mnt/interfaces at S38). With the DHCP version of
# /mnt/interfaces (udhcpc_opts -b) udhcpc keeps asking in the background when no server answers.
# If eth0 has no IPv4 address here, it gets the fallback address below. When a DHCP lease comes later,
# /etc/udhcpc.d/60cnx (written below, run by udhcpc after 50default has added the leased address)
# removes the fallback address.
# Every boot, and every DHCP lease after this point, is logged to /mnt/cnx/boot_log.txt.

CNX_FALLBACK=192.168.1.101/24
CNX_LOG=/mnt/cnx/boot_log.txt
# /mnt/cnx/fallback_ip.txt, if present, names the fallback instead: one line such as 192.168.1.100/24
# (the install script writes it from the card's previous fixed address, so MATLAB keeps working unchanged)
if [ -f /mnt/cnx/fallback_ip.txt ]; then
    cnx_fb=$(tr -d '\357\273\277\r' < /mnt/cnx/fallback_ip.txt | grep -v '^[[:space:]]*#' | grep -o -E '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/[0-9]+' | head -n 1)
    [ -n "$cnx_fb" ] && CNX_FALLBACK=$cnx_fb
fi

cnx_eth0_ips() {
    ip -4 -o addr show dev eth0 2>/dev/null | awk '{print $4}' | tr '\n' ' ' | sed 's/ $//'
}

if [ "$1" = "start" ]; then
    mkdir -p /mnt/cnx
    cat > /etc/udhcpc.d/60cnx <<'EOF'
#!/bin/sh
# CNX Semi (/mnt/init.d/S20cnx_net.sh): log DHCP leases, remove the fallback address once there is a lease
if [ "$1" = "bound" ]; then
    cnx_fb=""
    if [ -f /tmp/cnx_fallback ]; then
        cnx_fb=$(cat /tmp/cnx_fallback)
        [ "${cnx_fb%/*}" != "$ip" ] && ip addr del $cnx_fb dev $interface
        rm -f /tmp/cnx_fallback
        cnx_fb=", fallback $cnx_fb removed"
    fi
    echo "$(date '+%Y-%m-%d_%H:%M:%S') boot $(cat /proc/sys/kernel/random/boot_id) dhcp lease $interface $ip router $router$cnx_fb" >> /mnt/cnx/boot_log.txt
    sync
fi
exit 0
EOF
    chmod 755 /etc/udhcpc.d/60cnx

    cnx_ips=$(cnx_eth0_ips)
    if [ -n "$cnx_ips" ]; then
        cnx_how="address $cnx_ips"
    else
        ip link set dev eth0 up
        ip addr add $CNX_FALLBACK dev eth0
        echo $CNX_FALLBACK > /tmp/cnx_fallback
        cnx_how="no address (no DHCP answer yet): fallback $(cnx_eth0_ips)"
    fi
    cnx_how="$cnx_how, mac $(cat /sys/class/net/eth0/address), hostname $(hostname)"
    echo "+++ CNX: eth0 $cnx_how"
    echo "$(date '+%Y-%m-%d_%H:%M:%S') boot $(cat /proc/sys/kernel/random/boot_id) eth0 $cnx_how" >> $CNX_LOG
    sync
fi
