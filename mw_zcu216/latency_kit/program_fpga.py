#!/usr/bin/env python3
"""Program a bitstream on the ZCU216 over 1GbE from Python, the way MATLAB's "Program Target Device" does it on the
MathWorks R2021a image: copy the files over SSH, mw_setboot (fills /mnt/hdlcoder_rd, sets bitstream_image /
fdt_image / hdlrdname in /mnt/uboot.env), reboot; U-Boot loads the new bitstream and device tree, Linux runs the
reference design's init.sh and rftool + mw-rf-init (RF_Init.cfg). /mnt/init.d and /mnt/cnx are not touched.

  python program_fpga.py --ip 192.168.1.100 --bit x.bit --dtb x.dtb --init-dir hdlcoder_rd --rd-name "<RD name>"
  python program_fpga.py --ip 192.168.1.100 --from-card-backup ..\\routeB\\card_backup_<date>   (the same design
                                                                                     the card had: a safe first test)
  --no-reboot   stop after mw_setboot (the new bitstream loads at the next power-up or reboot)
  --show        only print what the board boots now, change nothing
Needs the CNX SSH key (S30cnx_sshkey.sh + cnx/authorized_keys on the card).
"""
import argparse
import hashlib
import os
import sys
import time
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zcu216_link as zl  # noqa: E402

REMOTE = "/tmp/cnx_prog"


def read_uboot_env(path):
    """Variables of a U-Boot environment file (fw_env.config: /mnt/uboot.env, size 0x8000, no redundant copy)."""
    data = open(path, "rb").read()
    crc = int.from_bytes(data[:4], "little")
    ok = (zlib.crc32(data[4:]) & 0xFFFFFFFF) == crc
    env = {}
    for item in data[4:].split(b"\0"):
        if not item:
            break
        k, _, v = item.decode("ascii", "replace").partition("=")
        env[k] = v
    return env, ok


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def board_state(ssh):
    out = ssh.run("cat /proc/sys/kernel/random/boot_id; fw_printenv bitstream_image fdt_image hdlrdname 2>&1; "
                  "cat /mnt/hdlcoder_rd/rdname.conf 2>/dev/null; echo; pidof rftool >/dev/null && echo rftool running; true")
    return out.strip().splitlines()


def from_card_backup(d):
    env, ok = read_uboot_env(os.path.join(d, "uboot.env"))
    if not ok:
        print("warning: uboot.env CRC does not match")
    name = lambda v: v.replace("/mnt/", "").lstrip("/")
    bit = os.path.join(d, name(env.get("bitstream_image", "system.bit")))
    dtb = os.path.join(d, name(env.get("fdt_image", "devicetree.dtb")))
    rd = env.get("hdlrdname") or open(os.path.join(d, "hdlcoder_rd", "rdname.conf")).read().strip()
    return bit, dtb, os.path.join(d, "hdlcoder_rd"), rd, env


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", required=True)
    ap.add_argument("--port", type=int, default=22)
    ap.add_argument("--bit"); ap.add_argument("--dtb"); ap.add_argument("--init-dir"); ap.add_argument("--rd-name")
    ap.add_argument("--from-card-backup")
    ap.add_argument("--no-reboot", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--wait", type=int, default=300, help="seconds to wait for the board after reboot")
    a = ap.parse_args()
    ssh = zl.Ssh(a.ip, port=a.port)
    t0 = time.time()
    before = board_state(ssh)
    print("board now:\n  " + "\n  ".join(before))
    if a.show:
        return 0
    if a.from_card_backup:
        bit, dtb, initdir, rd, env = from_card_backup(a.from_card_backup)
        print(f"from the card backup: bitstream_image={env.get('bitstream_image')} fdt_image={env.get('fdt_image')} "
              f"hdlrdname={rd}")
    else:
        bit, dtb, initdir, rd = a.bit, a.dtb, a.init_dir, a.rd_name
    if not (bit and dtb and initdir and rd):
        ap.error("give --bit --dtb --init-dir --rd-name, or --from-card-backup")
    for p in (bit, dtb):
        if not os.path.isfile(p):
            ap.error(f"no file {p}")
    if not os.path.isdir(initdir):
        ap.error(f"no folder {initdir}")

    print(f"1 copy to {REMOTE}: {os.path.basename(bit)} ({os.path.getsize(bit)} B), {os.path.basename(dtb)}, "
          f"{os.path.basename(initdir)}/ ({len(os.listdir(initdir))} files)")
    ssh.run(f"rm -rf {REMOTE} && mkdir -p {REMOTE}/init")
    ssh.put([bit, dtb], REMOTE + "/")
    skip = {os.path.basename(bit), os.path.basename(dtb)}       # a card's hdlcoder_rd also holds them: send once
    files = [os.path.join(initdir, f) for f in os.listdir(initdir) if f not in skip]
    if files:
        ssh.put(files, REMOTE + "/init/")
    rb, rd_ = os.path.basename(bit), os.path.basename(dtb)
    remote_md5 = ssh.run(f"md5sum {REMOTE}/{rb} {REMOTE}/{rd_}").split()
    if remote_md5[0] != md5(bit) or remote_md5[2] != md5(dtb):
        raise RuntimeError(f"copy check failed: {remote_md5}")
    print("  md5 on the board matches")

    print(f"2 mw_setboot {rb} {rd_} init '{rd}'")
    out = ssh.run(f"mw_setboot {REMOTE}/{rb} {REMOTE}/{rd_} {REMOTE}/init '{rd}' && sync", timeout=120)
    print("  " + "\n  ".join(out.strip().splitlines()))
    after = ssh.run("fw_printenv bitstream_image fdt_image hdlrdname; cat /mnt/hdlcoder_rd/rdname.conf; echo; "
                    "for v in bitstream_image fdt_image; do f=$(fw_printenv -n $v); md5sum /mnt/${f#/mnt/}; done"
                    ).strip().splitlines()
    print("  boot settings now:\n    " + "\n    ".join(after))
    sums = " ".join(after)
    if md5(bit) not in sums or md5(dtb) not in sums:
        raise RuntimeError("the files U-Boot will load do not have the md5 of the files given")
    print("  the bitstream and device tree U-Boot will load have the md5 of the files given")
    if a.no_reboot:
        print(f"done without reboot ({time.time() - t0:.0f} s): the new bitstream loads at the next boot")
        return 0

    print("3 reboot")
    boot0 = before[0]
    try:
        ssh.run("sync; (sleep 1; reboot) >/dev/null 2>&1 &", timeout=20, check=False)
    except Exception:
        pass
    zl.wait_for(a.ip, a.port, up=False, timeout=90, step=1)
    print(f"  board went down after {time.time() - t0:.0f} s")
    zl.wait_for(a.ip, a.port, up=True, timeout=a.wait)
    print(f"  SSH back after {time.time() - t0:.0f} s")
    zl.wait_for(a.ip, 30431, up=True, timeout=120)
    print(f"  iiod (30431) up after {time.time() - t0:.0f} s")
    time.sleep(5)
    now = board_state(ssh)
    print("board now:\n  " + "\n  ".join(now))
    tail = ssh.run("tail -n 4 /mnt/cnx/boot_log.txt 2>/dev/null; tail -n 3 /mnt/rf_init.log 2>/dev/null", check=False)
    print("  boot_log / rf_init.log:\n    " + "\n    ".join(tail.strip().splitlines()))
    ok = now[0] != boot0 and any(rd in l for l in now) and any("rftool running" in l for l in now)
    print(f"{'OK' if ok else 'CHECK'}: new boot {'yes' if now[0] != boot0 else 'NO'}, RD name {'set' if any(rd in l for l in now) else 'NOT SET'}, "
          f"rftool {'running' if any('rftool running' in l for l in now) else 'NOT running'}; {time.time() - t0:.0f} s in all")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
