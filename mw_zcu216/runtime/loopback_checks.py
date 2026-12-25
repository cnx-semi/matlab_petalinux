#!/usr/bin/env python3
"""The checks 0 to 9 of the first test with the XM650 loopback card, from the PC, through the runtime server on the board.

    python loopback_checks.py --fake                        everything against the model, about a minute
    python loopback_checks.py --board ADDRESS --label pc01 [--only 1,2,3] [--minutes 60]

List and limits: host_software_architecture.html chapter 9 (architecture repository), 2026-12-25. Needs numpy. THE CHECKS TRANSMIT:
on the board only with the loopback card fitted, no antennas, and after the user's yes.
Results: OUT/results.jsonl, and OUT/delays.csv, which collects the delays over all power cycles for check 4.

Check 6 compares only the place of the echo itself, and writes the files with which the program of the architecture session compares level
and noise. Check 0 (converter settings) was added on 2026-12-25; if it fails, stop. A raw record holds the DAC and the ADC words of the same clock (window_if_snapshot.html)."""
import argparse
import csv
import json
import os
import socket
import sys
import threading
import time

import numpy as np

from frame_header import parse_packet

PAIRS = {0: 3, 1: 2, 2: 1, 3: 0}                            # TX -> RX, both from 0: ../hw_ref/XM650_loopback_card.md
SET = dict(RadarMat_ChIdx=255, Out_HeaderEn=1, Window_Enable=1, Window_Index=0, Out_RangeStart=0, Out_RangeNum=64, Acc_Flip=3, SubcAlloc_Mode=0,
           Acc_Num=32, Out_DopplerNum=3, Out_FrameStep=1, RangeWin_Type=1, Snap_Mode=0, Tx_GainMode=0)
GAINS = (1, 2, 4, 8, 16, 32, 48)                            # 48 is about -6 dBFS at the DAC (implementation note, model)
ADC_LIMIT_DB = -6.0                                         # no higher gain when the ADC peak is above this


class CommandError(Exception):
    def __init__(self, code, text):
        super().__init__("%s: %s" % (code, text))
        self.code = code


class Board:
    def __init__(self, host, control=30440, data=30441):
        self.at, self.n, self.answers, self.events, self.has = (host, data), 0, {}, [], threading.Condition()
        self.s = socket.create_connection((host, control), 5)
        self.s.settimeout(None)
        threading.Thread(target=self._read, daemon=True).start()
        self.hello = self.call("hello", name="loopback_checks", protocol=3)
        self.call("take_control", name="loopback_checks")
        threading.Thread(target=self._alive, daemon=True).start()

    def _read(self):
        try:
            for line in self.s.makefile("rb"):
                m = json.loads(line)
                with self.has:
                    if m.get("event") == "status":
                        self.status = m["status"]
                    elif "event" in m:
                        self.events.append(m)
                    else:
                        self.answers[m["id"]] = m
                    self.has.notify_all()
        except (OSError, ValueError):
            pass

    def _alive(self):
        while True:
            time.sleep(3)
            try:
                self.call("keep_alive")
            except (OSError, CommandError, TimeoutError):
                return

    def call(self, cmd, **a):
        with self.has:
            self.n += 1
            n = self.n
            self.s.sendall(json.dumps(dict(a, id=n, cmd=cmd)).encode() + b"\n")
            if not self.has.wait_for(lambda: n in self.answers, 30):
                raise TimeoutError("no answer to %s" % cmd)
            m = self.answers.pop(n)
        if not m["ok"]:
            raise CommandError(m["error"]["code"], m["error"]["text"])
        return m["result"]

    def event(self, name, seconds, **want):
        def find():
            return next((e for e in self.events if e["event"] == name and all(e.get(k) == v for k, v in want.items())), None)
        with self.has:
            if not self.has.wait_for(find, seconds):
                raise TimeoutError("the event %s does not come" % name)
            return find()

    def regs(self, **v):
        self.call("write_set", name="checks", registers=v)

    def read(self, *names):
        return self.call("read_registers", names=list(names))["registers"]

    def data(self):
        with self.has:
            self.events = [e for e in self.events if e["event"] != "data_connected"]
        s = socket.create_connection(self.at, 5)
        s.settimeout(30)
        self.event("data_connected", 5)
        return s

    def set_up(self, profile):
        n = self.call("apply_profile", name=profile)["setup_id"]
        e = self.event("setup_done", 120, setup_id=n)
        if not e["ok"]:
            raise RuntimeError("set-up failed at %s: %s" % (e["failed_step"], e["error"]["text"]))
        self.hello = self.call("hello", name="loopback_checks", protocol=3)
        self.regs(**SET)
        self.regs(**{"TxIntGain_Ch%d" % k: 1 for k in range(4)})
        return e["setup"]["alignment"]

    def start(self, frames, tag):
        with self.has:                                      # the numbers begin again after a set-up: forget the old ends
            self.events = [e for e in self.events if e["event"] != "capture_ended"]
        return self.call("start_capture", frames=frames, host_tag=tag)["capture_number"]

    def capture(self, frames):
        """[(header, cells)] of a short capture without its end record, and the event of its end."""
        s = self.data()
        try:
            n = self.start(frames, 1 + int(time.time()) % 60000)
            out = list(packets(s))
        finally:
            s.close()
        return out[:-1], self.event("capture_ended", 10, capture_number=n)

    def record(self, start=8192, save=None):
        """Raw samples of the same clocks: rx [4, n], tx [4, n]. start 8192: the signal has arrived at the ADC."""
        self.regs(Snap_Mode=1, Snap_RxTap=0, Snap_Mask=255, Snap_Start=start, Snap_Len=32768)
        regs = self.read() if save else None
        try:
            f, e = self.capture(1)
        finally:
            self.regs(Snap_Mode=0)
        if not f or e["reason"] != "done" or not all("snapshot" in h for h, _ in f):
            raise RuntimeError("no raw record: %s %s" % (e["reason"], e["errors"]))
        a = np.concatenate([np.frombuffer(b, "<i2", h["snapshot"]["bins"] * h["snapshot"]["symbols"] * 32).reshape(-1, 8, 4) for h, b in f]).astype(float)
        z = np.stack([a[..., 3] + 1j * a[..., 2], a[..., 1] + 1j * a[..., 0]], -1).transpose(1, 0, 2).reshape(8, -1)
        if save:
            write_file(save, f[0][0], regs, self.hello, rx=iq(z[:4]), tx=iq(z[4:]), start=start)
        return z[:4], z[4:]

    def picture(self, frames=8, **v):
        """Cells of a normal capture: complex [frame, range, speed, rx, tx]."""
        self.regs(**dict(SET, **v))
        f, e = self.capture(frames)
        if e["reason"] != "done" or not f:
            raise RuntimeError("capture: %s %s" % (e["reason"], e["errors"]))
        return np.stack([cells(h, b) for h, b in f]), f, e


def iq(z):
    return np.stack([z.real, z.imag], -1).round().astype("<i2")


def write_file(path, header, registers, hello, **arrays):
    """Record file, format in LOOPBACK_TEST.md."""
    text = lambda x: np.array(json.dumps(x))
    np.savez_compressed(path, header=text(header), registers=text(registers), setup=text(hello["status"]["setup"]), build=text(hello["build"]), format=np.array(1), **arrays)


def take(s, n):
    b, k = bytearray(n), 0
    v = memoryview(b)
    while k < n:
        m = s.recv_into(v[k:])
        if not m:
            raise EOFError("the data connection was closed")
        k += m
    return b


def packets(s):
    """(header, bytes behind the header) until the end record, which is the last one given."""
    while True:
        h = parse_packet(bytes(take(s, 112)))
        body = take(s, h["frame_bytes"] - 112)
        yield h, body
        if h["end_record"]:
            return


def cells(h, b):
    r, d = h["range_bins_sent"], h["doppler_bins"]
    a = np.frombuffer(b, "<i2", r * d * 32).reshape(r, d, 8, 4).astype(np.float32)
    return np.stack([a[..., 3] + 1j * a[..., 2], a[..., 1] + 1j * a[..., 0]], -1).reshape(r, d, 4, 4)     # channel 4 rx + tx


def db(x):
    return 10 * np.log10(np.maximum(x, 1e-30))


def path(rx, tx):
    """One DAC stream to one ADC stream: (delay in samples, gain in dB, correlation in dB below a perfect one)."""
    n = len(tx)
    A, B = np.fft.fft(tx), np.fft.fft(rx)
    x = B * A.conj()
    c = np.fft.ifft(x)
    k = int(np.argmax(abs(c[:n // 2])))                      # the ADC is later than the DAC
    f = np.fft.fftfreq(n)
    use = np.flatnonzero(abs(A) ** 2 > 0.05 * np.mean(abs(A) ** 2))
    use = use[abs(f[use]) < 0.4]
    d = 0.0
    for _ in range(3):                                      # phase slope over the band, weighted
        y = x[use] * np.exp(2j * np.pi * f[use] * (k + d))
        y = y * np.exp(-1j * np.angle(y.sum()))
        w = abs(y)
        g = f[use] - np.average(f[use], weights=w)
        d -= np.sum(w * g * np.angle(y)) / np.sum(w * g * g) / (2 * np.pi)
    e = np.sum(abs(tx) ** 2)
    return k + d, float(db(abs(c[k]) ** 2 / e ** 2)), float(db(abs(c[k]) ** 2 / (e * np.sum(abs(rx) ** 2))))


def gain(b, v):
    b.regs(**{"TxIntGain_Ch%d" % k: v for k in range(4)})


# ---------------------------------------------------------------------------------------------------- the checks
def check_0(b, a):
    """Converter settings: zone, calibration mode and inverse sinc as the profile needs them; no fall towards the upper band edge."""
    got = b.hello["status"]["setup"].get("converters") or {}
    want = dict(dac_zone=2, adc_zone=2, adc_calibration=2, dac_inverse_sinc=0) if a.profile == "loopback" else {}
    wrong = ["%s = %s" % (k, sorted(set(got.get(k, ["not read"])), key=str)) for k, v in want.items() if set(got.get(k, [])) != {v}]
    gain(b, a.gain)
    rx, tx = b.record()
    fall = max(edge(rx[r], tx[t]) for t, r in PAIRS.items())
    if fall > 10:                                           # ideal DAC in zone 1 instead of 2: 23 dB between middle and upper edge
        wrong.append("the upper band edge is %.0f dB below the middle, as with the DAC in the wrong zone" % fall)
    return not wrong, "; ".join(wrong) or "settings right, upper band edge %.1f dB below the middle" % fall, dict(converters=got, fall_db=fall)


def edge(rx, tx):
    """Response in the middle against the highest used frequencies, in dB."""
    n = 512
    A, B = (np.fft.fft(x[:len(x) // n * n].reshape(-1, n) * np.hanning(n), axis=1) for x in (tx, rx))
    p, h = (abs(A) ** 2).mean(0), abs((B * A.conj()).mean(0)) / np.maximum((abs(A) ** 2).mean(0), 1e-30)
    f = np.fft.fftfreq(n)
    used = p > 0.1 * np.median(p[abs(f) < 0.2])
    top = f[used].max()
    return float(20 * np.log10(np.median(h[used & (abs(f) < 0.05)]) / np.median(h[used & (f > top - 0.03)])))


def check_1(b, a):
    """Levels: each step of the gain changes the level by its value, no clipping."""
    rows, best = [], 1
    for g in GAINS:
        gain(b, g)
        rx, tx = b.record()
        lev = [path(rx[r], tx[t])[1] + float(db(np.mean(abs(tx[t]) ** 2))) for t, r in PAIRS.items()]
        top = [float(20 * np.log10(max(abs(x.real).max(), abs(x.imag).max(), 1) / 32768)) for x in (rx, tx)]
        rows.append(dict(gain=g, signal_db=np.round(lev, 2).tolist(), adc_peak_dbfs=round(top[0], 1), dac_peak_dbfs=round(top[1], 1)))
        clipped = top[0] > -0.1 or top[1] > -0.1
        if clipped:
            break
        best = g
        if top[0] > ADC_LIMIT_DB:
            break
    steps = [np.array(q["signal_db"]) - p["signal_db"] - 20 * np.log10(q["gain"] / p["gain"]) for p, q in zip(rows, rows[1:])]
    worst = max((float(abs(x).max()) for x in steps), default=99.0)
    a.gain = best
    return worst <= 0.5 and not clipped, "gain %d is used from here, ADC peak %.1f dBFS, largest error of a step %.2f dB" % (best, rows[-1]["adc_peak_dbfs"], worst), dict(rows=rows)


def check_2(b, a):
    """Which TX arrives at which RX."""
    gain(b, a.gain)
    rx, tx = b.record()
    lev = np.array([[path(rx[r], tx[t])[1] for r in range(4)] for t in range(4)])
    found = {t: int(np.argmax(lev[t])) for t in range(4)}
    rest = min(lev[t, r] - max(lev[t, q] for q in range(4) if q != r) for t, r in found.items())
    p = abs(find_echo(b)[0]) ** 2                           # and from the cells: finer for the empty pairs
    peak = db(p.mean(0).max((0, 1)))                        # rx, tx
    empty = [[r + 1, t + 1, round(float(peak[PAIRS[t], t] - peak[r, t]), 1)] for t in range(4) for r in range(4) if r != PAIRS[t]]
    text = ", ".join("TX%d-RX%d" % (t + 1, r + 1) for t, r in found.items())
    return found == PAIRS and rest > 20, "%s; the 12 empty pairs are at least %.0f dB lower" % (text, min(x[2] for x in empty)), dict(record_db=np.round(lev, 1).tolist(), empty_rx_tx_db=empty)


def find_echo(b):
    """Moves the 64 cells until the echo of all four loops is in them. Returns the cells and PhyCal_Delay (clocks of 2 samples)."""
    for w in range(8):
        z, _, _ = b.picture(4, PhyCal_Delay=2, Window_Index=w)
        p = (abs(z) ** 2).mean(0).max(1)                     # range, rx, tx
        at = [int(np.argmax(p[:, r, t])) for t, r in PAIRS.items()]
        good = [p[at[t], r, t] > 100 * np.median(p[:, r, t]) for t, r in PAIRS.items()]
        if all(good) and max(at) - min(at) < 8:
            delay = 2 + (64 * w + min(at) - 20) // 2         # the echo near cell 20
            if delay < 2:
                return z, 2
            return b.picture(4, PhyCal_Delay=delay)[0], delay
    raise RuntimeError("no echo of the four loops in 512 cells")


def check_3(b, a):
    """Direction of the spectrum: the ADC samples against the DAC samples, and against their mirror picture."""
    gain(b, a.gain)
    rx, tx = b.record()
    d = []
    for t, r in PAIRS.items():                              # both at the same delay: the highest of 16384 random values would hide 10 dB
        n = rx.shape[1]
        one, two = (abs(np.fft.ifft(np.fft.fft(rx[r]) * np.fft.fft(x).conj())[:n // 2]) ** 2 for x in (tx[t], tx[t].conj()))
        k = int(np.argmax(np.maximum(one, two)))
        near = slice(max(0, k - 8), k + 9)
        d.append(float(db(one[k] / two[near].mean()) if one[k] > two[k] else -db(two[k] / one[near].mean())))
    word = "normal" if min(d) > 0 else "mirrored" if max(d) < 0 else "different between the loops"
    a.direction = word
    return min(map(abs, d)) >= 30 and word[0] in "nm", "%s; the other direction is %.0f dB lower" % (word, min(map(abs, d))), dict(direction=word, db=np.round(d, 1).tolist())


def check_4(b, a):
    """The same delay after each start. The verdict is over all power cycles in delays.csv."""
    p = os.path.join(a.out, "delays.csv")
    for k in range(3):
        al = b.set_up(a.profile)
        gain(b, a.gain)
        rx, tx = b.record()
        d = [path(rx[r], tx[t])[0] for t, r in PAIRS.items()]
        new = not os.path.exists(p)
        with open(p, "a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["label", "boot_id", "alignment", "profile", "build", "time", "mts", "TX1", "TX2", "TX3", "TX4"])
            w.writerow([a.label, b.hello["boot_id"], al["id"], a.profile, b.hello["build"], time.strftime("%Y-%m-%d %H:%M:%S"), json.dumps(al["latency"])] + ["%.4f" % x for x in d])
    with open(p, newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["profile"] == a.profile and r["build"] == str(b.hello["build"])]
    x = np.array([[float(r["TX%d" % k]) for k in (1, 2, 3, 4)] for r in rows])
    spread, boots = float((x.max(0) - x.min(0)).max()), len({r["boot_id"] for r in rows})
    text = "%d starts in %d power cycles: delay changes by %.3f samples at most" % (len(rows), boots, spread)
    if spread >= 0.1:
        return False, text, dict(spread=spread)
    return (True if boots >= 5 else None), text + ("" if boots >= 5 else "; %d more power cycles needed" % (5 - boots)), dict(spread=spread, mean=np.round(x.mean(0), 3).tolist())


def check_5(b, a):
    """One long capture: no line at a speed, and a steady phase."""
    gain(b, a.gain)
    delay = find_echo(b)[1]
    z, _, _ = b.picture(40, PhyCal_Delay=delay, Out_DopplerNum=128)
    p, worst, drift = (abs(z) ** 2).mean(0), -99.0, 0.0
    for t, r in PAIRS.items():
        q = p[:, :, r, t]
        k = int(np.argmax(q[:, 64]))
        far = np.r_[0:60, 69:128]                           # without speed 0 and the sides of the window
        floor = np.median(q[:, far])
        worst = max(worst, float(db(q[k, far].max() / floor)))
        ph = np.unwrap(np.angle(z[:, k, 64, r, t]))
        drift = max(drift, float(np.degrees(ph.max() - ph.min())))
    return worst < 6 and drift < 2, "largest line %.1f dB above the floor, phase moves by %.2f degrees" % (worst, drift), dict(line_db=worst, phase_deg=drift)


def check_6(b, a):
    """The place of the echo: raw record against the cells of a normal capture. The constant part is unknown, so the loops are compared."""
    gain(b, a.gain)
    name = os.path.join(a.out, "check6_%s_%s" % (a.label or "x", time.strftime("%Y%m%d_%H%M%S")))
    rx, tx = b.record(save=name + "_raw.npz")
    raw = np.array([path(rx[r], tx[t])[0] for t, r in PAIRS.items()])
    delay = find_echo(b)[1]
    z, f, _ = b.picture(16, PhyCal_Delay=delay, Out_DopplerNum=128)
    write_file(name + "_cells.npz", f[0][0], b.read(), b.hello, cells=np.stack([iq(x) for x in z]))
    p, at = (abs(z) ** 2).mean(0)[:, 64], []
    for t, r in PAIRS.items():
        k = int(np.argmax(p[:, r, t]))
        if not 0 < k < 63:
            raise RuntimeError("the echo is at the edge of the cells")
        m, c, q = np.log(p[k - 1:k + 2, r, t])
        at.append(k + 0.5 * (m - q) / (m - 2 * c + q))
    d = (np.array(at) - at[0]) - (raw - raw[0])
    ok = float(abs(d).max()) < 0.3
    return (None if ok else False), "place of the echoes equal within %.2f samples; level and noise: to be compared by the program of the architecture session, files %s_*.npz" % (abs(d).max(), name), dict(raw=raw.round(3).tolist(), cells=np.round(at, 3).tolist())


def watch(s, seconds=1e9, stop=None):
    """Reads frames without keeping them. Checks each header; gives the errors."""
    t0, n, bad, last, size, asked = time.time(), 0, [], None, 0, False
    for h, body in packets(s):
        size += h["frame_bytes"]
        if last is not None and h["kept_number"] <= last["kept_number"]:
            bad.append("frame %d after %d" % (h["kept_number"], last["kept_number"]))
        if h["end_record"]:
            return dict(frames=n, total=h["kept_number"], chip_drops=h["chip_drops"], errors=bad[:20], mbyte_s=round(size / 1e6 / max(time.time() - t0, 0.01), 1))
        if last is not None:
            steps = h["kept_number"] - last["kept_number"]
            if h["time_ticks"] - last["time_ticks"] != steps * watch.period:
                bad.append("time between frames %d and %d" % (last["kept_number"], h["kept_number"]))
        n, last = n + 1, h
        if stop and not asked and time.time() - t0 > seconds:
            asked = True
            stop()


def live(b, **v):
    r = dict(SET, Out_DopplerNum=128, Out_FrameStep=4, **v)
    b.regs(**r)
    watch.period = r["Acc_Num"] * 128 * 768 * r["Out_FrameStep"]
    s = b.data()
    return s, b.start(0, 7)


def check_7(b, a):
    """The data path for a long time at the planned rate."""
    gain(b, a.gain)
    s, n = live(b)
    try:
        r = watch(s, a.minutes * 60, lambda: b.call("stop"))
    finally:
        s.close()
    e = b.event("capture_ended", 20, capture_number=n)
    lost = r["total"] - r["frames"]
    ok = not r["errors"] and not lost and not r["chip_drops"] and e["reason"] == "stopped" and not e["errors"] and b.hello["build"] == b.read("IPCore_Timestamp")["IPCore_Timestamp"]
    return (ok if a.minutes >= 60 or not ok else None), "%d frames in %.1f minutes, %.1f MB/s, %d lost, %d errors%s" % (r["frames"], a.minutes, r["mbyte_s"], lost, len(r["errors"]) + len(e["errors"]), "" if a.minutes >= 60 else "; one hour is asked"), dict(r, end=e)


def check_8(b, a):
    """Slow PC, cable out, stop in a capture: whole frames are lost and counted, the next capture is good."""
    gain(b, a.gain)
    said, ok = [], True

    def next_good():
        _, f, e = b.picture(5)
        return len(f) == 5 and e["reason"] == "done" and not e["errors"] and b.read("RadarMat_Idle")["RadarMat_Idle"] == 1
    s, n = live(b)
    time.sleep(a.pause)                                     # the PC does not read
    r = watch(s, 1, lambda: b.call("stop"))
    s.close()
    e = b.event("capture_ended", 20, capture_number=n)
    count = r["frames"] + e["runtime_drops"] + r["chip_drops"] == r["total"]
    ok &= count and not r["errors"] and next_good()
    said.append("PC stops for %.0f s: %d frames lost, %s" % (a.pause, r["total"] - r["frames"], "all counted" if count else "NOT all counted"))
    s, n = live(b)
    take(s, 200000)
    s.close()                                               # as a pulled cable: in the middle of a frame
    time.sleep(1)
    s = b.data()
    r = watch(s, 1, lambda: b.call("stop"))
    s.close()
    good = r["frames"] > 0 and not r["errors"] and next_good()
    ok &= good
    said.append("connection lost: %s" % ("goes on with whole frames" if good else "FAILED"))
    s, n = live(b)
    b.call("stop")
    r = watch(s)
    s.close()
    good = b.event("capture_ended", 20, capture_number=n)["reason"] == "stopped" and next_good()
    ok &= good
    said.append("stop at once: %s" % ("good" if good else "FAILED"))
    # Is the transmitter silent after the stop? A record from its first sample on: until the new signal has gone through the loop, the
    # ADC shows what was sent BEFORE the trigger. Compared with a record at TX gain 0.
    s, n = live(b)
    r = watch(s, 1, lambda: b.call("stop"))
    s.close()
    b.event("capture_ended", 20, capture_number=n)
    rx, tx = b.record(start=0)
    gone = int(min(path(rx[q], tx[t])[0] for t, q in PAIRS.items())) - 64
    gain(b, 0)
    quiet = b.record()[0]
    gain(b, a.gain)
    if gone < 32:
        said.append("silent after the stop: NOT PROVEN, the loop is too short")
        return (None if ok else False), "; ".join(said), dict(stop=r)
    rise = float(db((abs(rx[:, :gone]) ** 2).mean(1) / (abs(quiet) ** 2).mean(1)).max())
    ok &= rise < 6                                          # a transmitter still on is tens of dB above
    said.append("after the stop the ADC is %.1f dB above its noise without signal (%d samples)" % (rise, gone))
    return ok, "; ".join(said), dict(stop=r)


def check_9(b, a):
    """No stage: commands are refused and no motor register changes."""
    names = [n for n in b.read() if (n.startswith("App_Motor") and "Encode" not in n) or n.startswith("Scan_")]
    before, wrong = b.read(*names), []
    for c, v in (("start_pass", dict(mode="stepped", direction="up", points=100, host_tag=1)), ("go_bottom", {}), ("pause", {}), ("continue", {}),
                 ("finish_without_recording", {}), ("confirm_end", dict(end="bottom"))):
        try:
            b.call(c, **v)
            wrong.append(c + " was accepted")
        except CommandError as e:
            if e.code != "no_stage":
                wrong.append("%s: %s" % (c, e.code))
    for n in ("App_MotorStart", "Scan_Mode"):
        try:
            b.regs(**{n: 1})
            wrong.append("%s was written" % n)
        except CommandError:
            pass
    if b.read(*names) != before:
        wrong.append("a motor register has changed")
    if b.call("status").get("stage", 0) is not None:
        wrong.append("the status shows a stage")
    return not wrong, "; ".join(wrong) or "all six commands refused, %d motor and scan registers unchanged" % len(names), {}


CHECKS = [check_0, check_1, check_2, check_3, check_4, check_5, check_6, check_7, check_8, check_9]


def main(argv=None):
    p = argparse.ArgumentParser(description="The nine checks with the loopback card")
    p.add_argument("--board", help="address of the board")
    p.add_argument("--fake", action="store_true", help="a board without hardware on this PC")
    p.add_argument("--control-port", type=int, default=30440)
    p.add_argument("--data-port", type=int, default=30441)
    p.add_argument("--profile", default="loopback")
    p.add_argument("--only", default="0,1,2,3,4,5,6,7,8,9")
    p.add_argument("--label", default="")
    p.add_argument("--gain", type=int, default=1, help="TX gain when check 1 is left out")
    p.add_argument("--minutes", type=float, default=None, help="length of check 7; default 60, with --fake 0.1")
    p.add_argument("--pause", type=float, default=5.0)
    p.add_argument("--out", default="loopback_results")
    a = p.parse_args(argv)
    if a.fake == bool(a.board):
        p.error("either --board or --fake")
    a.minutes = a.minutes if a.minutes is not None else 0.1 if a.fake else 60.0
    a.host, fake = a.board, None
    if a.fake:
        import tempfile
        import hw_fake
        from radar_runtime import Runtime
        fake = Runtime(hw_fake.FakeHw(), hw_fake.make_folder(tempfile.mkdtemp(prefix="radar_fake_")), "127.0.0.1", (0, 0), None)
        a.host, (a.control_port, a.data_port) = "127.0.0.1", fake.ports
    os.makedirs(a.out, exist_ok=True)
    b = Board(a.host, a.control_port, a.data_port)
    b.set_up(a.profile)
    print("board %s, image %s, build %s, profile %s" % (b.hello["board_id"], b.hello["bitstream"], b.hello["build"], a.profile), flush=True)
    failed = 0
    for k in [int(x) for x in a.only.split(",")]:
        f, t = CHECKS[k], time.time()
        try:
            ok, text, more = f(b, a)
        except (RuntimeError, CommandError, OSError, EOFError, TimeoutError, ValueError) as e:
            ok, text, more = False, "%s: %s" % (type(e).__name__, e), {}
            time.sleep(1)
            if b.call("status")["state"] == "live":
                b.call("stop")
                time.sleep(2)
        word = {True: "PASSED", False: "FAILED", None: "OPEN  "}[None if ok is None else bool(ok)]
        failed += word == "FAILED"
        print("%d %s %s  (%s, %.0f s)" % (k, word, text, f.__doc__.split(":")[0].split(".")[0], time.time() - t), flush=True)
        with open(os.path.join(a.out, "results.jsonl"), "a") as o:
            o.write(json.dumps(dict(check=k, result=word.strip(), text=text, label=a.label, fake=a.fake, time=time.strftime("%Y-%m-%d %H:%M:%S"), boot_id=b.hello["boot_id"],
                                    build=b.hello["build"], profile=a.profile, gain=a.gain, more=more), default=float) + "\n")
    try:
        gain(b, 1)
        b.call("release_control")
    finally:
        if fake:
            fake.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
