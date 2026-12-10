# CNX Semi: run the rftool built for this image from the SD card (fixed MTS target, MTS log) in place of
# the built-in /usr/bin/rftool. See /mnt/cnx/README.txt.
#
# /etc/init.d/user_init (S97) sources this file with $1 = start, before /etc/init.d/sdinit (S99) starts
# /usr/bin/rftool and /usr/bin/mw-rf-init. The root file system is in RAM: the copy below is lost at the
# next boot, so removing this file (or /mnt/cnx/rftool) brings back the MathWorks rftool.

CNX_DIR=/mnt/cnx
CNX_LOG=$CNX_DIR/boot_log.txt

if [ "$1" = "start" ] && [ -f $CNX_DIR/rftool ]; then
    cnx_boot=$(cat /proc/sys/kernel/random/boot_id)
    cnx_md5=$(md5sum $CNX_DIR/rftool | cut -d ' ' -f 1)
    if [ -f $CNX_DIR/rftool.md5 ] && [ "$cnx_md5" != "$(cut -d ' ' -f 1 $CNX_DIR/rftool.md5)" ]; then
        cnx_result="rftool on the SD card does not match rftool.md5: built-in rftool kept"
    elif cp $CNX_DIR/rftool /usr/bin/rftool.cnx && chmod 755 /usr/bin/rftool.cnx; then
        [ -f /usr/bin/rftool.mw ] || cp /usr/bin/rftool /usr/bin/rftool.mw
        mv -f /usr/bin/rftool.cnx /usr/bin/rftool
        cnx_result="rftool from the SD card, md5 $cnx_md5"
    else
        cnx_result="could not copy the SD card rftool: built-in rftool kept"
    fi
    echo "+++ CNX: $cnx_result"
    echo "$(date '+%Y-%m-%d_%H:%M:%S') boot $cnx_boot $cnx_result" >> $CNX_LOG
    sync
fi
