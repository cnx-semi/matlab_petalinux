#!/usr/bin/env python3
"""Tests of radar_runtime.py against the board without hardware (hw_fake.py). python -B test_radar_runtime.py"""
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hw_fake
from frame_header import parse_header
from radar_runtime import Runtime, is_motor

SET = dict(RadarMat_ChIdx=255, Out_HeaderEn=1, Window_Enable=1, Window_Index=0, Out_RangeStart=0, Out_RangeNum=64, Acc_Flip=3, SubcAlloc_Mode=0,
           Acc_Num=32, Out_DopplerNum=3, Out_FrameStep=1, RangeWin_Type=1)


class Host:
    def __init__(self, r, name="test"):
        self.r, self.name, self.n, self.events, self.answers, self.has = r, name, 0, [], {}, threading.Condition()
        self.s = socket.create_connection(("127.0.0.1", r.ports[0]))
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.s.makefile("rb"):
                m = json.loads(line)
                with self.has:
                    if "event" in m:
                        self.events.append(m)
                    else:
                        self.answers[m["id"]] = m
                    self.has.notify_all()
        except OSError:
            pass

    def call(self, cmd, **a):
        """The result, or the code of the error as a string."""
        self.n += 1
        n = self.n
        self.s.sendall(json.dumps(dict(a, id=n, cmd=cmd)).encode() + b"\n")
        with self.has:
            assert self.has.wait_for(lambda: n in self.answers, 20), cmd
            m = self.answers.pop(n)
        return m["result"] if m["ok"] else m["error"]["code"]

    def wait(self, name, seconds=20, **want):
        def find():
            return next((e for e in self.events if e["event"] == name and all(e.get(k) == v for k, v in want.items())), None)
        with self.has:
            assert self.has.wait_for(find, seconds), "no event %s, there are %s" % (name, [e["event"] for e in self.events if e["event"] != "status"])
            return find()

    def data(self):
        s = socket.create_connection(("127.0.0.1", self.r.ports[1]))
        s.settimeout(10)
        self.wait("data_connected")
        return s


def take(s, n):
    b = b""
    while len(b) < n:
        p = s.recv(min(1 << 20, n - len(b)))
        if not p:
            raise EOFError
        b += p
    return b


def frames(s):
    """Headers and cells until the end record."""
    out = []
    while True:
        b = take(s, 112)
        h = parse_header(b)
        body = take(s, h["frame_bytes"] - 112)
        out.append((h, body))
        if h["end_record"]:
            return out


class Base(unittest.TestCase):
    stage, startup, speed = "none", "loopback", 20.0

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="radar_test_")
        hw_fake.make_folder(self.folder, self.stage, self.startup)
        self.more()
        self.hw = hw_fake.FakeHw(self.speed)
        self.r = Runtime(self.hw, self.folder, "127.0.0.1", (0, 0), None)
        self.h, self.socks = Host(self.r), []

    def more(self):
        pass

    def tearDown(self):
        self.r.close()
        self.h.s.close()
        for s in self.socks:
            s.close()
        shutil.rmtree(self.folder, ignore_errors=True)
        moved = [n for n in self.hw.written if is_motor(n)]
        self.assertEqual(moved, [], "a motor register was written")

    def ready(self):
        self.assertEqual(self.h.call("take_control", name="test"), {})
        end = time.time() + 5
        while self.h.call("status")["state"] == "setup" and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(self.h.call("status")["state"], "idle")

    def capture(self, n, tag=77, **regs):
        self.assertIn("registers", self.h.call("write_set", name="t", registers=dict(SET, **regs)))
        s = self.h.data()
        self.socks.append(s)
        r = self.h.call("start_capture", frames=n, host_tag=tag)
        self.assertIn("capture_number", r)
        return s, r["capture_number"]


class Normal(Base):
    def test_capture(self):
        self.ready()
        for k in (1, 2):
            s, n = self.capture(12, tag=100 + k)
            self.assertEqual(n, k)
            f = frames(s)
            s.close()
            self.assertEqual([h["kept_number"] for h, _ in f], list(range(13)))
            self.assertTrue(all(h["host_tag"] == 100 + k and h["capture_number"] == k for h, _ in f))
            e = self.h.wait("capture_ended", capture_number=k)
            self.assertEqual((e["reason"], e["total"], e["runtime_drops"], e["errors"], e["stage"]), ("done", 12, 0, [], None))

    def test_four_pairs(self):
        self.ready()
        s, _ = self.capture(1, PhyCal_Delay=50)
        body = frames(s)[0][1]
        a = struct.unpack("<%dh" % (len(body) // 2), body)
        power = [0.0] * 16
        for i in range(0, len(a), 32):
            for ch in range(16):
                j = i + 4 * (ch // 2) + (2 if ch % 2 == 0 else 0)
                power[ch] += a[j] ** 2 + a[j + 1] ** 2
        self.assertEqual(sorted(sorted(range(16), key=lambda c: -power[c])[:4]), [3, 6, 9, 12])     # 4 rx + tx: RX1-TX4, RX2-TX3, RX3-TX2, RX4-TX1

    def test_endless_and_stop(self):
        self.ready()
        s, n = self.capture(0, Out_DopplerNum=128, Out_FrameStep=4)
        got = []
        t = threading.Thread(target=lambda: got.extend(frames(s)))
        t.start()
        time.sleep(0.6)
        self.assertEqual(self.h.call("start_capture", frames=1, host_tag=1), "busy")
        self.assertEqual(self.h.call("write_register", name="Acc_Num", value=16), "busy")
        self.assertEqual(self.h.call("stop"), {})
        t.join(10)
        e = self.h.wait("capture_ended", capture_number=n)
        self.assertEqual(e["reason"], "stopped")
        self.assertEqual(e["total"], len(got) - 1 + e["runtime_drops"] + e["chip_drops"])
        self.assertGreater(len(got), 5)
        self.assertEqual(self.hw.r["Capture_Stop"], 0)

    def test_link(self):
        self.ready()
        s = self.h.data()
        n, got = 9 << 20, []
        t = threading.Thread(target=lambda: got.append(take(s, n)))
        t.start()
        self.assertEqual(self.h.call("link_test", bytes=n), dict(sent=n))
        t.join(10)
        self.assertEqual(got[0], struct.pack("<%dQ" % (n // 8), *range(n // 8)))
        self.assertEqual(self.h.call("link_test", bytes=9), "bad_request")

    def test_registers(self):
        self.ready()
        c = self.h.call
        self.assertEqual(c("write_register", name="Cal_Id", value=0xA55A), dict(registers=dict(Cal_Id=0xA55A)))
        self.assertEqual(c("read_registers", names=["Cal_Id"]), dict(registers=dict(Cal_Id=0xA55A)))
        for n in ("App_MotorStart", "App_MotorCmd", "Scan_Mode", "Scan_Start", "RadarMat_Trigger", "Capture_Stop", "IPCore_Reset", "Rx_SampleCnt", "Nothing"):
            self.assertEqual(c("write_register", name=n, value=1), "bad_register", n)
        for n, v in (("Out_HeaderEn", 0), ("PhyCal_Delay", 1), ("Cal_Id", 1 << 16), ("Cal_Id", 1.5), ("Cal_Id", True)):
            self.assertEqual(c("write_register", name=n, value=v), "bad_register", (n, v))
        self.assertEqual(c("write_set", name="x", registers=dict(Acc_Num=64, Scan_Mode=1)), "bad_register")
        self.assertNotEqual(self.hw.r["Acc_Num"], 64)           # all or nothing
        self.hw.faults["dead_register"] = 1
        self.assertEqual(c("write_register", name="Cal_Id", value=0x5AA5), "readback")

    def test_no_stage(self):
        self.ready()
        st = self.h.call("status")
        self.assertIn("stage", st)
        self.assertIsNone(st["stage"])
        for x in ("start_pass", "pause", "continue", "go_bottom", "finish_without_recording", "confirm_end"):
            self.assertEqual(self.h.call(x), "no_stage", x)

    def test_control(self):
        self.ready()
        b = Host(self.r, "other")
        self.assertEqual(b.call("take_control", name="other"), "in_use")
        self.assertEqual(b.call("write_register", name="Cal_Id", value=1), "no_control")
        self.assertEqual(b.call("status")["controller"], "test")
        self.assertEqual(self.h.call("release_control"), {})
        self.assertEqual(b.call("take_control", name="other"), {})
        self.assertEqual(b.call("nonsense"), "unknown_command")
        b.s.sendall(b"not json\n")
        self.assertEqual(b.call("status")["controller"], "other")
        b.s.close()

    def test_new_alignment(self):
        self.ready()
        a = self.h.call("hello", name="test", protocol=3)
        r = self.h.call("apply_profile", name="245.76")
        self.assertEqual(r["steps"], ["stop", "converters", "align", "check"])
        self.assertTrue(self.h.wait("setup_done", setup_id=r["setup_id"])["ok"])
        b = self.h.call("hello", name="test", protocol=3)
        self.assertNotEqual(a["alignment"]["id"], b["alignment"]["id"])
        self.assertEqual(b["status"]["setup"]["profile"], "245.76")
        with open(os.path.join(self.folder, "state.json")) as f:
            self.assertEqual(json.load(f), dict(setup_id=2, alignments=2, startup="loopback"))
        self.assertEqual(self.h.call("apply_profile", name="none"), "unknown_profile")

    def test_switched_off_profile(self):
        self.ready()
        p = os.path.join(self.folder, "profiles", "245.76", "profile.json")
        with open(p) as f:
            d = json.load(f)
        with open(p, "w") as f:
            json.dump(dict(d, disabled="A test."), f)
        self.assertEqual(self.h.call("apply_profile", name="245.76"), "not_usable")
        self.assertEqual(self.h.call("hello", name="test", protocol=3)["converters"]["dac_zone"], [2] * 16)

    def test_setup_fails(self):
        self.ready()
        for step in ("converters", "align", "check"):
            self.hw.faults[step] = 1
            n = self.h.call("apply_profile", name="loopback")["setup_id"]
            e = self.h.wait("setup_done", setup_id=n)
            self.assertEqual((e["ok"], e["failed_step"]), (False, step))
            self.assertEqual(self.h.call("start_capture", frames=1, host_tag=1), "no_setup")
            self.assertEqual(self.h.call("read_registers"), "no_setup")
        n = self.h.call("apply_profile", name="loopback")["setup_id"]
        self.assertTrue(self.h.wait("setup_done", setup_id=n)["ok"])


class Faults(Base):
    def test_all(self):
        """Every fault ends in idle, and the next capture is good."""
        self.ready()
        for fault, reason in (("stall", "dma_stalled"), ("silent", "no_frames"), ("no_end", "dma_stalled"), ("err_flags", "chip_error"), ("wrong_number", "chip_error")):
            self.hw.faults[fault] = 99 if fault == "stall" else 1
            s, n = self.capture(4)
            e = self.h.wait("capture_ended", capture_number=n)
            self.hw.faults.clear()
            self.assertEqual(e["reason"], reason if fault != "stall" else "no_frames", fault)
            s.close()
            time.sleep(0.05)
            self.h.events.clear()
            s, n = self.capture(4, tag=5)
            self.assertEqual(len(frames(s)), 5, fault)
            self.assertEqual(self.h.wait("capture_ended", capture_number=n)["reason"], "done", fault)
            s.close()
            self.h.events.clear()

    def test_drop_and_damage(self):
        self.ready()
        self.hw.faults.update(chip_drop=2, damage=1)
        s, n = self.capture(10)
        f = frames(s)
        e = self.h.wait("capture_ended", capture_number=n)
        self.assertEqual((e["chip_drops"], e["total"], len(f)), (2, 10, 8))
        self.assertEqual(len(e["errors"]), 1)

    def test_clock_lost(self):
        self.ready()
        real, self.hw.clock_ok = self.hw.clock_ok, lambda p: False
        self.assertEqual(self.h.call("start_capture", frames=1, host_tag=1), "no_setup")
        self.assertEqual(self.h.call("status")["setup"]["error"]["code"], "clock_not_locked")
        self.hw.clock_ok = real

    def test_slow_host(self):
        """The host does not read: whole frames are thrown away, the DMA goes on, what comes is whole."""
        self.ready()
        self.hw.speed = 200.0
        s, n = self.capture(400, Out_DopplerNum=128, Acc_Num=16)
        e = self.h.wait("capture_ended", 60, capture_number=n)
        self.assertEqual((e["reason"], e["total"]), ("done", 400))
        self.assertGreater(e["runtime_drops"], 0)
        f = frames(s)
        self.assertEqual(len(f) - 1, 400 - e["runtime_drops"] - e["chip_drops"])

    def test_cable_out(self):
        """The data connection breaks in a capture; a new one starts at a frame limit."""
        self.ready()
        s, n = self.capture(0)
        take(s, 5000)
        s.close()
        time.sleep(0.3)
        self.h.events.clear()
        s = self.h.data()
        self.assertTrue(self.h.wait("data_connected")["capture"]["running"])
        self.h.call("stop")
        self.assertGreaterEqual(len(frames(s)), 1)

    def test_alone(self):
        """A capture nobody controls any more does not transmit for ever."""
        import radar_runtime
        old = radar_runtime.CONTROL_S, radar_runtime.LIVE_ALONE_S
        radar_runtime.CONTROL_S, radar_runtime.LIVE_ALONE_S = 0.6, 0.6
        try:
            self.ready()
            s, n = self.capture(0)
            self.assertEqual(self.h.wait("capture_ended", 8, capture_number=n)["reason"], "stopped")
        finally:
            radar_runtime.CONTROL_S, radar_runtime.LIVE_ALONE_S = old


class DamagedStage(Base):
    """A damaged setting means: a stage is fitted."""

    def more(self):
        with open(os.path.join(self.folder, "stage.json"), "wb") as f:
            f.write(b'{"stage": "no')

    def test(self):
        self.ready()
        g = self.h.call("status")["stage"]
        self.assertEqual((g["confirmed"], g["ticks_per_mm"], g["up_sign"]), (False, 8000, -1))
        for x in ("start_pass", "go_bottom", "confirm_end"):
            self.assertEqual(self.h.call(x), "not_built", x)
        s, n = self.capture(2)
        self.assertEqual(len(frames(s)), 3)


class OtherWords(DamagedStage):
    def more(self):
        with open(os.path.join(self.folder, "stage.json"), "w") as f:
            f.write('{"stage": "None"}')


class NoStartup(Base):
    startup = None

    def test(self):
        self.h.call("take_control", name="test")
        self.assertEqual(self.h.call("status")["state"], "no_setup")
        h = self.h.call("hello", name="test", protocol=3)
        self.assertEqual((h["register_map"], h["design"], h["bitstream"]), (None, None, None))
        self.assertEqual(self.h.call("write_register", name="Cal_Id", value=1), "no_setup")
        self.assertEqual([p["usable"] for p in self.h.call("list_profiles")["profiles"]], [True, True])
        os.remove(os.path.join(self.folder, "profiles", "loopback", "clock.cfg"))
        self.assertEqual(self.h.call("apply_profile", name="loopback"), "not_usable")
        r = self.h.call("apply_profile", name="245.76", redo="all", startup=True)
        self.assertIn("clock", r["steps"])
        self.assertTrue(self.h.wait("setup_done")["ok"])
        self.assertEqual(self.h.call("list_profiles")["startup"], "245.76")


if __name__ == "__main__":
    unittest.main(verbosity=1)
