"""Test of board_setup.py against a small fake rftool (replies in the form of rftool's C code). No board."""
import contextlib
import io
import os
import socket
import tempfile
import threading

import board_setup as bs

# The registers used, from the two presets of librfclk.so.1 (xrfclk_LMK_conf.h, xilinx-v2020.2)
P0 = {0x100: 0x6A, 0x13A: 0x01, 0x13B: 0x40, 0x160: 0, 0x161: 0x19, 0x162: 0x44, 0x166: 0, 0x167: 0, 0x168: 0xC0}
P1 = dict(P0)
P1.update({0x100: 0x6C, 0x13B: 0x2C, 0x161: 0x04, 0x162: 0x64, 0x168: 0x19})
READY = [1, 15, 15, 1, 1]
n_ok = 0
bs.CLOSE_WAIT_S = 0


def listen():
    s = socket.socket()                 # Python 3.7 has no socket.create_server
    s.bind(("127.0.0.1", 0))
    s.listen(3)
    return s


class Fake:
    """One client at a time, data connection first, one CR LF line for each command."""
    def __init__(self):
        self.regs = dict(P0); self.regs.update({0x15F: 0x3E, 0x16E: 0x1B, 0x182: 2, 0x183: 2})
        self.tiles, self.card, self.sent, self.lat = [list(READY) for _ in range(8)], 1, [], [[96, 100, 98, 102]]
        self.mts_status, self.target, self.conv = 0, None, {}
        self.d, self.c = listen(), listen()
        self.ports = [str(self.c.getsockname()[1]), str(self.d.getsockname()[1])]
        threading.Thread(target=self.serve, daemon=True).start()

    def reply(self, line):
        w = line.split()
        if w[0] == "ClkBoardPresent": return "ClkBoardPresent %d" % self.card
        if w[0] == "rfclkReadReg": return "rfclkReadReg 0 2 %s %d" % (w[3], self.regs[int(w[3])])
        if w[0] == "GetIPStatus": return "GetIPStatus " + " ".join(" ".join(map(str, t)) for t in self.tiles) + "  1 "
        if w[0] in ("SetNyquistZone", "SetInvSincFIR", "SetCalibrationMode"): self.conv[tuple(w[:-1])] = w[-1]
        if w[0] == "GetNyquistZone": return line + " " + self.conv.get(("SetNyquistZone",) + tuple(w[1:]), "1")
        if w[0] == "GetInvSincFIR": return line + " " + self.conv.get(("SetInvSincFIR",) + tuple(w[1:]), "0") + " "
        if w[0] == "GetCalibrationMode": return line + " " + self.conv.get(("SetCalibrationMode",) + tuple(w[1:]), "2")
        if w[0] == "SetExtParentclk" and int(w[2]) > 1: return "ERROR: CMD: SetExtParentclk: EXECUTE"
        if w[0] == "MultiConverter_Sync":
            lat = self.lat[min(sum(x.startswith("Multi") for x in self.sent) // 2, len(self.lat) - 1)]
            return "MultiConverter_Sync %d %d 0 1 0 1 %s 0 1 " % (self.mts_status, self.target or max(lat), " ".join(map(str, lat)))
        return line

    def serve(self):
        while True:
            d, _ = self.d.accept(); c, _ = self.c.accept()
            c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for line in c.makefile("r"):
                line = line.strip()
                if line == "disconnect": break
                r = self.reply(line); self.sent.append(line)
                c.sendall(r.encode() + b"\r\n")
            c.close(); d.close()


def go(fake, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = bs.main(["--ports"] + fake.ports + list(args))
    return rc, out.getvalue()


def check(name, cond, info=""):
    global n_ok
    if not cond:
        raise SystemExit("FAIL %s\n%s" % (name, info))
    n_ok += 1


tmp = tempfile.mkdtemp()
bs.BOOT_LOG, targets = os.path.join(tmp, "rf_init.log"), os.path.join(tmp, "t.txt")
bs.fixed_targets.__defaults__ = (targets,)

f = Fake(); rc, o = go(f, "status")
check("good board", rc == 0 and "REFCLK 245.760 MHz, SYSREF 7.6800" in o and o.count("ready") == 8 and "RESULT: good" in o, o)
check("status only reads", all(x.split()[0] in ("ClkBoardPresent", "rfclkReadReg", "GetIPStatus") for x in f.sent), f.sent)
f.regs.update(P1); rc, o = go(f, "status"); check("preset 1", "REFCLK 250.000 MHz, SYSREF 10.0000" in o, o)
f.regs[0x13B] = 0x80; rc, o = go(f, "status"); check("7.8125 MHz", "SYSREF 7.8125" in o, o)
f.regs[0x183] = 4; rc, o = go(f, "status"); check("PLL2 lost", rc == 1 and "NOT LOCKED" in o, o)
f.regs[0x16E] = 0; rc, o = go(f, "status"); check("lock not shown", rc == 0 and "PLL2 (makes the clocks) not shown" in o, o)
f.tiles[3] = [1, 15, 6, 0, 0]; rc, o = go(f, "status"); check("tile down", rc == 1 and "ADC tile 225  NOT READY: state 6" in o, o)
f.tiles[3] = [0, 0, 0, 0, 0]; rc, o = go(f, "status"); check("tile off", rc == 0 and "ADC tile 225  off" in o, o)
f.card = 0; rc, o = go(f, "status"); check("no card", rc == 1 and "NOT FOUND" in o, o)
with open(bs.BOOT_LOG, "w") as h: h.write("rf_init: SENDING: x\nrf_init: RECEIVED: ERROR: CMD: SetExtParentclk\n")
f = Fake(); rc, o = go(f, "status"); check("boot log errors shown", "1 errors" in o and "SetExtParentclk" in o, o)

rc, o = go(f, "align", "--count", "3")
check("align", rc == 0 and o.count("one result in 3 runs") == 2 and "not ensured" in o, o)
check("DAC first", [x for x in f.sent if x.startswith("Multi")][:2] == ["MultiConverter_Sync 1 -1 15", "MultiConverter_Sync 0 -1 15"])
f = Fake(); f.lat = [[96, 100, 98, 102], [96, 100, 98, 104]]; rc, o = go(f, "align", "--count", "2")
check("latency moves", rc == 1 and "2 DIFFERENT results" in o, o)
f = Fake(); f.mts_status = 8; rc, o = go(f, "align"); check("MTS status", rc == 1, o)
with open(targets, "w") as h: h.write("ADC 120\nDAC 120\n")
f = Fake(); f.target = 120; rc, o = go(f, "align"); check("fixed target used", rc == 0 and "not ensured" not in o, o)
f = Fake(); rc, o = go(f, "align"); check("fixed target ignored", rc == 1, o)

cfg = os.path.join(tmp, "a.cfg")
with open(cfg, "w") as h: h.write("SetExtParentclk 0 0\n\n# text\nStartUp 1 0\nSetExtParentclk 0 2\nStartUp 1 1\n")
f = Fake(); rc, o = go(f, "run", cfg)
check("run stops at the error", rc == 1 and "line 5 FAILED" in o and "StartUp 1 1" not in f.sent, o)
with open(cfg, "w") as h: h.write("SetExtParentclk 0 0\nMultiConverter_Sync 1 -1 15\n")
f = Fake(); rc, o = go(f, "run", cfg); check("run, then status", rc == 0 and "REFCLK" in o, o)
f = Fake(); f.mts_status = 1; rc, o = go(f, "run", cfg); check("run, MTS bad", rc == 1 and "FAILED" in o, o)
s = listen(); p = str(s.getsockname()[1]); s.close(); f.ports = [p, p]
rc, o = go(f, "status"); check("no rftool", rc == 2, o)
print("%d checks passed" % n_ok)
