#!/bin/bash
# CNX Semi: build rftool (with the fixed MTS target, ../project-spec/meta-user/recipes-apps/rftool/files) for
# the MathWorks R2021a ZCU216 image zcu216_sdcard_zynqrf_2021-05-21 (PetaLinux 2020.2) without PetaLinux,
# check it against the image, and make the SD card files (see README.md here and sdcard/cnx/README.txt).
#
#   build_rftool.sh [work dir] [output dir]
#
# work dir    default ~/cnx_rftool_r2021a (image root file system, Xilinx sources, build)
# output dir  default <work dir>/sdcard: copy its contents to the root of the board's SD card
# IMAGE_ZIP   the MathWorks SD card zip (default: the MATLAB R2021a support package folder, from WSL)
#
# Host: Ubuntu 20.04 (WSL is fine) with gcc-aarch64-linux-gnu qemu-user cmake git unzip cpio.
# rftool is linked against the image's own librfdc.so.1, librfclk.so.1 and libmetal.so.0, with the headers of
# the same release (embeddedsw and libmetal tag xilinx-v2020.2: RFdc driver 8.1, library 1.1).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
TREE=$(cd "$HERE/.." && pwd)
SRC=$TREE/project-spec/meta-user/recipes-apps/rftool/files
W=${1:-$HOME/cnx_rftool_r2021a}
OUT=${2:-$W/sdcard}
ZIP=${IMAGE_ZIP:-/mnt/c/ProgramData/MATLAB/SupportPackages/R2021a/3P.instrset/zynqrfpetalinuxbinaries.instrset/zcu216_sdcard_zynqrf_2021-05-21.zip}
TAG=xilinx-v2020.2
X=aarch64-linux-gnu-
R=$W/rootfs
INC=$W/sysroot/include
LIB=$W/sysroot/lib
FAILS=0
step() { echo "=== $*"; }
bad() { echo "FAIL: $*"; FAILS=$((FAILS + 1)); }

step "host tools"
for t in ${X}gcc ${X}strip ${X}readelf ${X}objdump qemu-aarch64 gcc cmake git unzip cpio md5sum; do
    command -v $t >/dev/null || { echo "missing $t: sudo apt-get install gcc-aarch64-linux-gnu qemu-user cmake git unzip cpio"; exit 1; }
done

step "root file system of the image ($ZIP)"
if [ ! -f $R/usr/bin/rftool ]; then
    mkdir -p $W/img $R
    unzip -o -q "$ZIP" rootfs.cpio.gz.u-boot -d $W/img
    # 64-byte U-Boot header, then cpio.gz; device nodes cannot be made without root (not needed)
    dd if=$W/img/rootfs.cpio.gz.u-boot bs=64 skip=1 status=none | zcat | \
        (cd $R && cpio -idm --no-absolute-filenames --quiet 2>/dev/null || true)
fi
ls $R/lib/libc-2.30.so $R/usr/lib/librfdc.so.1 $R/usr/lib/librfclk.so.1 $R/usr/lib/libmetal.so.0 >/dev/null

step "Xilinx sources, tag $TAG"
mkdir -p $W/src
if [ ! -d $W/src/embeddedsw/XilinxProcessorIPLib/drivers/rfdc ]; then
    rm -rf $W/src/embeddedsw
    git clone -q --filter=blob:none --no-checkout --depth 1 --branch $TAG \
        https://github.com/Xilinx/embeddedsw.git $W/src/embeddedsw
    git -C $W/src/embeddedsw sparse-checkout init --cone
    git -C $W/src/embeddedsw sparse-checkout set XilinxProcessorIPLib/drivers/rfdc XilinxProcessorIPLib/drivers/board_common
    git -c advice.detachedHead=false -C $W/src/embeddedsw checkout -q $TAG
fi
[ -d $W/src/libmetal ] || git -c advice.detachedHead=false clone -q --depth 1 --branch $TAG \
    https://github.com/Xilinx/libmetal.git $W/src/libmetal

step "headers (libmetal configured for Linux on aarch64, RFdc, rfclk)"
rm -rf $W/build/libmetal $INC
mkdir -p $INC $LIB
cmake -S $W/src/libmetal -B $W/build/libmetal \
    -DCMAKE_TOOLCHAIN_FILE=$W/src/libmetal/cmake/platforms/zynqmp-linux.cmake \
    -DWITH_DOC=OFF -DWITH_EXAMPLES=OFF -DWITH_TESTS=OFF -DWITH_STATIC_LIB=OFF -DWITH_SHARED_LIB=OFF \
    -DLIBRT_LIBRARIES=/usr/aarch64-linux-gnu/lib/librt.so \
    -DLIBUDEV_LIBRARY=$R/lib/libudev.so.1 -DLIBUDEV_INCLUDE_DIR=/usr/include > $W/build/libmetal_cmake.log
cp -r $W/build/libmetal/lib/include/metal $INC/
E=$W/src/embeddedsw/XilinxProcessorIPLib/drivers
cp $E/rfdc/src/xrfdc.h $E/rfdc/src/xrfdc_hw.h $E/rfdc/src/xrfdc_mts.h $E/board_common/src/rfclk/src/xrfclk*.h $INC/
# link-time names for the image's libraries
ln -sf $R/usr/lib/librfdc.so.1 $LIB/librfdc.so
ln -sf $R/usr/lib/librfclk.so.1 $LIB/librfclk.so
ln -sf $R/usr/lib/libmetal.so.0 $LIB/libmetal.so

step "rftool (flags of a PetaLinux target build)"
B=$W/build/rftool
rm -rf $B; mkdir -p $B; cp $SRC/* $B/
(cd $B && CC=${X}gcc CFLAGS="-O2 -pipe -g -Wall -I$INC" \
    LDFLAGS="-L$LIB -Wl,-rpath-link,$R/usr/lib:$R/lib -Wl,-O1 -Wl,--hash-style=gnu -Wl,--as-needed" \
    make -s 2> $W/build/rftool_warnings.txt)
echo "compiler warnings: $(grep -c 'warning:' $W/build/rftool_warnings.txt || true) (MathWorks code; none allowed in the CNX change)"
if grep -E 'mts_target\.c|rfdc_functions_w\.c:27[4-9][0-9]' $W/build/rftool_warnings.txt; then bad "warning in the CNX change"; fi
${X}strip -o $B/rftool.stripped $B/rftool

step "checks against the image"
needed() { ${X}readelf -d "$1" | sed -n 's/.*NEEDED.*\[\(.*\)\]/\1/p' | tr '\n' ' '; }
[ "$(needed $B/rftool.stripped)" = "$(needed $R/usr/bin/rftool)" ] && echo "ok   same libraries as the image's rftool: $(needed $R/usr/bin/rftool)" \
    || bad "libraries differ: $(needed $B/rftool.stripped)"
gv=$(${X}objdump -T $B/rftool.stripped | grep -o 'GLIBC_[0-9.]*' | sed 's/GLIBC_//' | sort -uV | tail -1)
[ "$(printf '%s\n' "$gv" 2.30 | sort -V | tail -1)" = "2.30" ] && echo "ok   newest glibc symbol $gv <= 2.30 (the image's)" || bad "needs glibc $gv"
lddr=$(qemu-aarch64 -L $R -E LD_TRACE_LOADED_OBJECTS=1 -E LD_BIND_NOW=1 -E LD_WARN=yes $B/rftool.stripped 2>&1)
if echo "$lddr" | grep -q -E "not found|undefined symbol"; then echo "$lddr"; bad "unresolved in the image"
else echo "ok   all libraries and symbols resolve in the image's root file system (ld.so under qemu)"; fi

step "unit test of mts_target.c (x86 -Werror, then aarch64 under qemu with the image's C library)"
T=$W/build/test; rm -rf $T; mkdir -p $T/run
gcc -Wall -Wextra -Werror -I$SRC -o $T/test_x86 $HERE/test/test_mts_target.c $SRC/mts_target.c
${X}gcc -O2 -Wall -Wextra -Werror -I$SRC -o $T/test_a64 $HERE/test/test_mts_target.c $SRC/mts_target.c
$T/test_x86 $T/run $TREE/mw_build_utils/mts_target.txt > $T/x86.txt || bad "x86 unit test: $(grep FAIL $T/x86.txt)"
tail -1 $T/x86.txt
qemu-aarch64 -L $R $T/test_a64 $T/run $TREE/mw_build_utils/mts_target.txt > $T/a64.txt || bad "aarch64 unit test: $(grep FAIL $T/a64.txt)"
tail -1 $T/a64.txt

step "SD card files in $OUT"
rm -rf $OUT; mkdir -p $OUT/cnx $OUT/init.d
cp $B/rftool.stripped $OUT/cnx/rftool
(cd $OUT/cnx && md5sum rftool > rftool.md5)
cp $HERE/sdcard/init.d/*.sh $OUT/init.d/
cp $HERE/sdcard/cnx/README.txt $HERE/sdcard/cnx/interfaces.static $OUT/cnx/
cp $HERE/sdcard/interfaces $OUT/interfaces
cp $TREE/mw_build_utils/mts_target.txt $OUT/mts_target.txt
# busybox sh and ifupdown need LF line ends, whatever git did on a Windows checkout
sed -i 's/\r$//' $OUT/init.d/*.sh $OUT/interfaces $OUT/cnx/interfaces.static
for s in $OUT/init.d/*.sh; do sh -n $s || bad "syntax $s"; done
(cd $OUT && find . -type f | sort | xargs ls -l | awk '{print "    " $5 "\t" $9}')
cat $OUT/cnx/rftool.md5

if [ $FAILS -ne 0 ]; then echo "=== $FAILS check(s) FAILED"; exit 1; fi
echo "=== all checks passed"
