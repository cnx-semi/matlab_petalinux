# CNX Semi: login users besides root, from the SD card. See /mnt/cnx/README.txt.
#
# /etc/init.d/user_init (S97) sources this file with $1 = start. The root file system is in RAM, so the users are
# made again at every boot. Each folder /mnt/cnx/users/<name>/ gives a user <name>:
# - made if missing (useradd: home /home/<name>, shell /bin/sh, own group). A new user's password field is "*":
#   no password login, key login only. Never empty: the image's dropbear runs with -B, which allows a blank
#   password. (Its dropbear 2019.78 lets a "!" locked account log in with a key too, so "!" would not lock it.)
# - the folder's contents are copied into the home at every boot; .ssh/authorized_keys there gives SSH key login
#   (Windows line ends removed). The home is in RAM: files made there on the board are gone after power off.
# - <name>: [a-z_][a-z0-9_-]*, at most 32 characters. Existing system users (uid below 1000, e.g. root) are skipped.
# The image has no sudo: root is reached with su (root's password) or with root's key (S30cnx_sshkey.sh).

if [ "$1" = "start" ] && [ -d /mnt/cnx/users ]; then
    # useradd is in /usr/sbin, which a command over SSH (ssh root@board "sh .../S35cnx_users.sh start") lacks:
    # dropbear gives it PATH=/usr/bin:/bin. user_init runs this file in a subshell, so the change stays here.
    PATH=/usr/sbin:/usr/bin:/sbin:/bin:$PATH
    cnx_log=""
    for cnx_dir in /mnt/cnx/users/*/; do
        [ -d "$cnx_dir" ] || continue
        cnx_u=$(basename "$cnx_dir")
        case "$cnx_u" in
            [!a-z_]* | *[!a-z0-9_-]*) cnx_log="$cnx_log $cnx_u(bad name: skipped)"; continue ;;
        esac
        if [ ${#cnx_u} -gt 32 ]; then cnx_log="$cnx_log $cnx_u(name too long: skipped)"; continue; fi
        cnx_uid=$(awk -F: -v u="$cnx_u" '$1 == u { print $3 }' /etc/passwd)
        if [ -n "$cnx_uid" ] && [ "$cnx_uid" -lt 1000 ]; then cnx_log="$cnx_log $cnx_u(system user: skipped)"; continue; fi
        cnx_new=""
        if [ -z "$cnx_uid" ]; then
            if ! useradd -m -d "/home/$cnx_u" -s /bin/sh "$cnx_u" > /dev/null 2>&1; then
                cnx_log="$cnx_log $cnx_u(useradd failed)"; continue
            fi
            sed -i "s/^$cnx_u:[^:]*:/$cnx_u:*:/" /etc/shadow
            cnx_new="new, "
        fi
        cnx_home=$(awk -F: -v u="$cnx_u" '$1 == u { print $6 }' /etc/passwd)
        cnx_gid=$(awk -F: -v u="$cnx_u" '$1 == u { print $4 }' /etc/passwd)
        mkdir -p "$cnx_home"
        cp -r "$cnx_dir." "$cnx_home/"
        cnx_ak="$cnx_home/.ssh/authorized_keys"
        if [ -f "$cnx_ak" ]; then
            tr -d '\r' < "$cnx_ak" | grep -v '^[[:space:]]*$' > /tmp/cnx_user_keys
            mv /tmp/cnx_user_keys "$cnx_ak"
        fi
        chown -R "$cnx_u:$cnx_gid" "$cnx_home"
        chmod go-w "$cnx_home"
        if [ -f "$cnx_ak" ]; then
            chmod 700 "$cnx_home/.ssh"
            chmod 600 "$cnx_ak"
            cnx_log="$cnx_log $cnx_u(${cnx_new}$(grep -c . "$cnx_ak") key(s))"
        else
            cnx_log="$cnx_log $cnx_u(${cnx_new}no .ssh/authorized_keys: no login)"
        fi
    done
    echo "$(date '+%Y-%m-%d_%H:%M:%S') boot $(cat /proc/sys/kernel/random/boot_id) users:$cnx_log" >> /mnt/cnx/boot_log.txt
    sync
fi
