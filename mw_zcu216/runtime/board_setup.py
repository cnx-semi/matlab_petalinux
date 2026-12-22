#!/usr/bin/env python3
"""Clock, converters and MTS of the ZCU216, run on the board's own Linux: no MATLAB, no host software.

    python3 board_setup.py status              read only: clock card, converter tiles, boot-time set-up log
    python3 board_setup.py align [--count N]   MTS for DAC and ADC, N times; says if the latency is the same each time
    python3 board_setup.py run FILE            send the rftool commands of FILE (as RF_Init.cfg), stop at the first error

Standard library only, Python 3.7 (the MathWorks R2021a image). It talks to the rftool that runs on the board (TCP 8082
and 8081). rftool serves one client: close MATLAB's connection first. `align` and `run` change the converters: not
while the radar runs. Exit code: 0 good, 1 something is wrong, 2 rftool cannot be reached.
"""
import argparse
import os
import socket
import sys
import time

BOOT_LOG = "/mnt/rf_init.log"      # written at boot by mw-rf-init, which sends /mnt/hdlcoder_rd/RF_Init.cfg to rftool
TARGETS = "/mnt/mts_target.txt"
LMK, VCXO_MHZ = 2, 160.0        # rftool's number of the LMK04828; oscillator of the CLK104 (fits both presets' names)

CLOSE_WAIT_S = 0.2              # rftool takes "disconnect" before the sockets close


class RftoolError(Exception):
    pass


class Rftool:
    def __init__(self, ip="127.0.0.1", cmd_port=8081, data_port=8082, timeout=20.0):
        self.data = socket.create_connection((ip, data_port), timeout)    # rftool accepts the data connection first
        self.sock = socket.create_connection((ip, cmd_port), timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.rx = b""

    def cmd(self, line):
        self.sock.sendall(line.strip().encode("ascii") + b"\r\n")
        while b"\n" not in self.rx:
            try:
                part = self.sock.recv(65536)
            except socket.timeout:
                raise ConnectionError("no answer to '%s': is another program (MATLAB) connected to rftool?" % line.strip())
            if not part:
                raise ConnectionError("rftool closed the connection after '%s'" % line.strip())
            self.rx += part
        reply, self.rx = self.rx.split(b"\n", 1)
        reply = reply.decode("ascii", "replace").strip()
        if "ERROR" in reply.upper():
            raise RftoolError("%s -> %s" % (line.strip(), reply))
        return reply

    def numbers(self, line):
        return [int(x) for x in self.cmd(line).split()[1:]]

    def close(self):
        try:
            self.sock.sendall(b"disconnect\r\n")
            time.sleep(CLOSE_WAIT_S)
        except OSError:
            pass
        self.sock.close()
        self.data.close()


def clock_from_registers(g):
    """LMK04828 registers (function address -> value) to (REFCLK, SYSREF in MHz, PLL1 lock, PLL2 lock).
    Lock is True, False, or None if the chip is not set to show it (TI: the LD output must select that lock signal)."""
    r = (g(0x160) & 15) << 8 | g(0x161)
    p = g(0x162) >> 5 & 7 or 8
    n = (g(0x166) & 3) << 16 | g(0x167) << 8 | g(0x168)
    vco = VCXO_MHZ * (2 if g(0x162) & 1 else 1) / max(r, 1) * p * n
    ref = vco / (g(0x100) & 31 or 32)
    sysref = vco / max((g(0x13A) & 31) << 8 | g(0x13B), 1)
    mux1, mux2 = g(0x15F) >> 3, g(0x16E) >> 3               # 1 = PLL1 lock, 2 = PLL2 lock, 3 = both
    pll1 = bool(g(0x182) & 2) if {mux1, mux2} & {1, 3} else None
    pll2 = bool(g(0x183) & 2) if {mux1, mux2} & {2, 3} else None
    return ref, sysref, pll1, pll2


def tiles_from_status(v):
    """GetIPStatus: 4 x (DAC 5 values, ADC 5 values) -> list of (name, enabled, state, powered, pll)."""
    out = []
    for t in range(4):
        for k, name in enumerate(("DAC", "ADC")):
            en, _blocks, state, power, pll = v[10 * t + 5 * k:10 * t + 5 * k + 5]
            out.append(("%s tile %d" % (name, (228 if k == 0 else 224) + t), en, state, power, pll))
    return out


def parse_mts(reply):
    v = [int(x) for x in reply.split()[1:]]
    if len(v) < 10:
        raise RftoolError("MTS answer not understood: %s" % reply)
    return {"status": v[0], "target": v[1], "offset": v[2:6], "latency": v[6:10]}


def fixed_targets(path=TARGETS):
    out = {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                w = line.split("#")[0].split()
                if len(w) >= 2 and w[0].upper() in ("ADC", "DAC"):
                    out[w[0].upper()] = int(w[1])
    except (OSError, ValueError):
        pass
    return out


def status(rf):
    ok = True
    if rf.numbers("ClkBoardPresent")[-1] != 1:
        print("clock card  NOT FOUND by rftool")
        ok = False
    else:
        def g(addr):
            return rf.numbers("rfclkReadReg 0 %d %d" % (LMK, addr))[-1]
        ref, sysref, pll1, pll2 = clock_from_registers(g)
        word = {True: "locked", False: "NOT LOCKED", None: "not shown by the chip"}
        print("clock card  REFCLK %.3f MHz, SYSREF %.4f MHz (from the registers)" % (ref, sysref))
        print("            PLL1 (to the reference input) %s, PLL2 (makes the clocks) %s" % (word[pll1], word[pll2]))
        ok = ok and pll2 is not False
    for name, en, state, power, pll in tiles_from_status(rf.numbers("GetIPStatus")):
        good = en and state == 15 and power == 1 and pll == 1
        print("%s  %s" % (name, "ready" if good else "off" if not en else
                             "NOT READY: state %d of 15, power %d, PLL lock %d" % (state, power, pll)))
        ok = ok and (good or not en)
    t = fixed_targets()
    print("MTS targets " + (", ".join("%s %d" % x for x in sorted(t.items())) if t else "none: the latency is free"))
    if os.path.exists(BOOT_LOG):
        with open(BOOT_LOG, errors="replace") as f:
            bad = [x.strip() for x in f if "ERROR" in x.upper()]
        print("boot set-up %s: %d errors" % (BOOT_LOG, len(bad)))
        for x in bad[:10]:
            print("            " + x)
    else:
        print("boot set-up no %s" % BOOT_LOG)
    return ok


def align(rf, count):
    ok, seen, targets = True, {"DAC": set(), "ADC": set()}, fixed_targets()
    for k in range(count):
        for name, kind in (("DAC", 1), ("ADC", 0)):         # MATLAB's order
            m = parse_mts(rf.cmd("MultiConverter_Sync %d -1 15" % kind))
            print("%2d %s  status %d  target %d  latency %s  offset %s" % (
                k + 1, name, m["status"], m["target"], m["latency"], m["offset"]))
            seen[name].add((m["target"], tuple(m["latency"])))
            if m["status"] != 0 or (name in targets and m["target"] != targets[name]):
                ok = False
    for name, s in seen.items():
        print("%s: %s" % (name, "one result in %d runs" % count if len(s) == 1 else "%d DIFFERENT results" % len(s)))
        ok = ok and len(s) == 1
    if set(targets) != {"DAC", "ADC"}:
        print("No fixed target for both types: the same latency at every power-up is not ensured.")
    return ok


def run(rf, path):
    with open(path, encoding="utf-8-sig") as f:
        lines = [x.strip() for x in f]
    for n, line in enumerate(lines, 1):
        if not line or line.startswith("#"):
            continue
        if line == "PAUSE":
            time.sleep(1)
            continue
        try:
            reply = rf.cmd(line)
            if line.split()[0] == "MultiConverter_Sync" and parse_mts(reply)["status"] != 0:
                raise RftoolError(reply)
        except RftoolError as e:
            print("line %d FAILED, stopped here: %s" % (n, e))
            return False
        print("line %d  %s" % (n, reply))
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="ZCU216 clock, converters and MTS, on the board")
    ap.add_argument("--ip", default="127.0.0.1", help=argparse.SUPPRESS)
    ap.add_argument("--ports", type=int, nargs=2, default=(8081, 8082), help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="do", required=True)
    sub.add_parser("status", help="read only")
    p = sub.add_parser("align", help="MTS for DAC and ADC")
    p.add_argument("--count", type=int, default=1)
    p = sub.add_parser("run", help="send a file of rftool commands")
    p.add_argument("file")
    a = ap.parse_args(argv)
    if a.do == "align" and a.count < 1:
        ap.error("--count must be 1 or more")
    if a.do == "run" and not os.path.isfile(a.file):
        ap.error("no file %s" % a.file)
    rf = None
    try:
        rf = Rftool(a.ip, *a.ports)
        ok = status(rf) if a.do == "status" else align(rf, a.count) if a.do == "align" else run(rf, a.file)
        if a.do == "run" and ok:
            ok = status(rf)
    except RftoolError as e:
        print("rftool refused: %s" % e)
        ok = False
    except OSError as e:
        print("rftool cannot be reached: %s" % e)
        return 2
    finally:
        if rf:
            rf.close()
    print("RESULT: " + ("good" if ok else "NOT GOOD"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
