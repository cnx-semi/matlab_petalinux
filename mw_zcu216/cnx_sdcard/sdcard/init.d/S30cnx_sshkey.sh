# CNX Semi: SSH login as root with the host PC's key, no password (for the Python host tools). See /mnt/cnx/README.txt.
#
# /etc/init.d/user_init (S97) sources this file with $1 = start. The root file system is in RAM, so the key is
# installed again at every boot from /mnt/cnx/authorized_keys (OpenSSH format, one public key per line; Windows line
# ends are removed). The image's dropbear (2019.78) accepts ecdsa-sha2-nistp256 and ssh-rsa keys, not ed25519.
# Keys already in /home/root/.ssh/authorized_keys are kept. Password login is not changed.

if [ "$1" = "start" ] && [ -f /mnt/cnx/authorized_keys ]; then
    mkdir -p /home/root/.ssh
    touch /home/root/.ssh/authorized_keys
    cat /home/root/.ssh/authorized_keys /mnt/cnx/authorized_keys | tr -d '\r' | grep -v '^[[:space:]]*$' \
        | awk '!seen[$0]++' > /tmp/cnx_authorized_keys
    mv /tmp/cnx_authorized_keys /home/root/.ssh/authorized_keys
    chmod go-w /home/root
    chmod 700 /home/root/.ssh
    chmod 600 /home/root/.ssh/authorized_keys
    echo "$(date '+%Y-%m-%d_%H:%M:%S') boot $(cat /proc/sys/kernel/random/boot_id) ssh: $(grep -c . /home/root/.ssh/authorized_keys) key(s) in /home/root/.ssh/authorized_keys" >> /mnt/cnx/boot_log.txt
    sync
fi
