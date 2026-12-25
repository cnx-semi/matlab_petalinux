#!/usr/bin/env python3
"""Runtime server of the ZCU216 radar: the board's side of the host software's protocol.

    python3 radar_runtime.py                      on the board, settings in /mnt/radar
    python3 radar_runtime.py --fake [--folder F]  on a PC: no hardware, a chip model with the XM650 loopback card

Messages: docs/PROTOCOL.md of mimo_ofdm_radar-host_software (version 3) and SETUP_PROTOCOL.md here. Standard library only,
Python 3.7. All hardware access is in hw_board.py; hw_fake.py has the same functions without hardware.

This version is for captures at one height (loopback test, live view, search of the delay). It NEVER writes a motor or
scan register, whatever the settings say: start_pass and go_bottom are refused, with no_stage or not_built.
Loading another FPGA image is not built either: ../latency_kit/program_fpga.py does it from the PC.
"""
import argparse
import collections
import inspect
import json
import os
import socket
import struct
import sys
import threading
import time
import zlib

from frame_header import HeaderError, parse_packet

HERE = os.path.dirname(os.path.abspath(__file__))
PROTOCOL, MAX_LINE = 3, 65536
CONTROL_PORT, DATA_PORT, FIND_PORT = 30440, 30441, 30432
CONTROL_S = 10.0                    # the control ends this long after the last message
LIVE_ALONE_S = 60.0                 # a capture without a controller stops after this time: it transmits
QUEUE_FRAMES, QUEUE_BYTES = 64, 64 << 20
TICKS_PER_MM, UP_SIGN = 8000, -1    # stage, as in the host's board entry
SYMBOL_S = 768 / 491.52e6
OPEN = ("hello", "status", "take_control", "read_registers", "list_profiles")
NEEDS_SETUP = ("start_pass", "start_capture", "go_bottom", "write_set", "write_register", "read_registers")
STAGE_CMDS = ("start_pass", "pause", "continue", "go_bottom", "finish_without_recording", "confirm_end")
# Written by the runtime only, or never. App_Motor* and Scan_* are refused by their names.
OWN = ("IPCore_Reset", "IPCore_Enable", "RadarMat_Trigger", "RadarMat_FrameNum", "Capture_Stop", "Hdr_HostTag", "Hdr_Temperature")


class Refused(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


class StepError(Exception):
    """A step of the set-up has failed. code: as in SETUP_PROTOCOL.md."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def close(s):
    if s:
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        s.close()


def listen(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((host, port))
    s.listen(5)
    return s


def register_map_id(regs):
    """The same checksum as board.py of the host software."""
    key = lambda r: (int(str(r["address"]), 0), r["name"])
    t = "\n".join("%s %s %s %s" % (r["name"], r["address"], r["access"], r["bits"]) for r in sorted(regs, key=key))
    return "%08x" % zlib.crc32(t.encode())


def is_motor(name):
    return name.startswith("App_Motor") or name.startswith("Scan_")


def pattern(first, count):
    """count u64 numbers from first on, little endian. Whole-number arithmetic: a loop would be too slow on the board."""
    base = pattern.cache.get(count)
    if base is None:
        ones = int.from_bytes(b"\1\0\0\0\0\0\0\0" * count, "little")
        zero = int.from_bytes(struct.pack("<%dQ" % count, *range(count)), "little")
        base = pattern.cache[count] = (zero, ones)
    return (base[0] + first * base[1]).to_bytes(8 * count, "little")


pattern.cache = {}


class Store:
    """The settings on the SD card.

        stage.json                {"stage": "none"}: no stage is fitted. Anything else, also a damaged file: a stage is fitted
        state.json                written by the runtime: setup_id, alignments, startup
        profiles/NAME/profile.json"""

    def __init__(self, folder):
        self.folder = folder
        try:
            with open(os.path.join(folder, "stage.json"), encoding="utf-8") as f:
                self.no_stage = json.load(f) == {"stage": "none"}
        except (OSError, ValueError):
            self.no_stage = False
        self.state = {"setup_id": 0, "alignments": 0, "startup": None}
        try:
            with open(os.path.join(folder, "state.json"), encoding="utf-8") as f:
                old = json.load(f)
            self.state.update({k: old[k] for k in self.state if k in old})
        except (OSError, ValueError, TypeError):
            pass

    def save(self, **changes):
        self.state.update(changes)
        p = os.path.join(self.folder, "state.json")
        try:
            with open(p + ".new", "w", encoding="utf-8") as f:
                json.dump(self.state, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(p + ".new", p)
        except OSError as e:
            print("state.json cannot be written: %s" % e, flush=True)

    def profiles(self):
        """name -> profile. 'why' is not empty when it cannot be used."""
        out, top = collections.OrderedDict(), os.path.join(self.folder, "profiles")
        for name in sorted(os.listdir(top)) if os.path.isdir(top) else []:
            d = os.path.join(top, name)
            p = {"name": name, "text": name, "why": "", "folder": d}
            try:
                with open(os.path.join(d, "profile.json"), encoding="utf-8") as f:
                    p.update(json.load(f))
                miss = [k for k in ("sample_clock_hz", "refclk_mhz", "bit", "build", "design", "header_version", "converters", "mts") if k not in p]
                miss += [p[k] for k in ("clock", "converters", "after_align") if p.get(k) and not os.path.isfile(os.path.join(d, p[k]))]
                if p.get("disabled"):                        # a text: why it is switched off on this card
                    p["why"] = str(p["disabled"])
                if miss:
                    p["why"] = "Missing in this profile: %s." % ", ".join(miss)
            except (OSError, ValueError, TypeError) as e:
                p["why"] = "profile.json cannot be read: %s" % e
            out[name] = p
        return out


class Runtime:
    def __init__(self, hw, folder, host="", ports=(CONTROL_PORT, DATA_PORT), find_port=FIND_PORT, regs=None):
        self.hw, self.store = hw, Store(folder)
        self.stage = not self.store.no_stage
        if regs is None:
            with open(os.path.join(HERE, "register_map.json"), encoding="utf-8") as f:
                regs = json.load(f)
        self.reg = {r["name"]: r for r in regs}
        self.map_id = register_map_id(regs)
        self.board_id, self.id_source = hw.identity()
        self.boot_id, self.service_id = hw.boot_id(), os.urandom(8).hex()
        self.lock = threading.RLock()
        self.clients, self.holder, self.holder_seen, self.alone_since = [], None, 0.0, None
        self.state, self.reason, self.cap, self.cap_n = "no_setup", "", None, 0
        self.profile = None
        self.setup = dict(valid=False, profile=None, setup_id=self.store.state["setup_id"], sample_clock_hz=None, clock_locked=False,
                          step=None, error=None, alignment=None)
        self.runtime_drops, self.data_sock, self.closed = 0, None, False
        self.q, self.q_bytes, self.q_has = collections.deque(), 0, threading.Condition()
        self.stop_flag, self.linking = False, False
        self.ctl, self.dat = listen(host, ports[0]), listen(host, ports[1])
        self.ports = self.ctl.getsockname()[1], self.dat.getsockname()[1]
        self.udp = None
        if find_port is not None:
            self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                self.udp.bind((host, find_port))
            except OSError as e:
                print("the search port %d is in use: %s" % (find_port, e), flush=True)
                self.udp.close()
                self.udp = None
        start = self.store.state["startup"]
        if start:
            try:
                self._begin_setup(start, "needed", False)
            except OSError as e:                                # rftool does not answer: say it in the status, do not end
                self.setup["error"] = dict(step="clock", code="clock_missing", text=str(e))
        for f in (self._accept_control, self._accept_data, self._tick) + ((self._answer_search,) if self.udp else ()):
            threading.Thread(target=f, daemon=True).start()

    # ------------------------------------------------------------------------------------------------ state
    def reg_read(self, name):
        return self.hw.read(int(self.reg[name]["address"], 0))

    def reg_write(self, name, value):
        assert not is_motor(name), "%s: this version never writes a motor register" % name
        self.hw.write(int(self.reg[name]["address"], 0), int(value) & 0xFFFFFFFF)

    def bitstream(self):
        return self.profile.get("bitstream", os.path.splitext(self.profile["bit"])[0]) if self.setup["valid"] else None

    def capture_info(self, c):
        return {k: c[k] for k in ("capture_number", "host_tag", "next_kept", "chip_drops", "running")} if c else None

    def status(self):
        with self.lock:
            stage = None
            if self.stage:
                enc = self.reg_read("App_MotorEncodeLive") if self.setup["valid"] else 0
                stage = dict(end="between", confirmed=False, encoder=enc - (1 << 32) if enc >> 31 else enc, zero_mm=None,
                             ticks_per_mm=TICKS_PER_MM, up_sign=UP_SIGN, motor_count=self.reg_read("App_MotorCmdCmpl") if self.setup["valid"] else 0)
            return dict(state=self.state, reason=self.reason, boot_id=self.boot_id, service_id=self.service_id,
                        controller=self.holder["name"] if self.holder else None, stage=stage,
                        capture=dict(self.capture_info(self.cap), point=0) if self.cap else None, setup=dict(self.setup),
                        queue=len(self.q), runtime_drops=self.runtime_drops, temperature_raw=self.hw.temperature_raw())

    # ------------------------------------------------------------------------------------------------ connections
    def _accept_control(self):
        while not self.closed:
            try:
                s, _ = self.ctl.accept()
            except OSError:
                return
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            c = dict(sock=s, lock=threading.Lock(), name="")
            with self.lock:
                self.clients.append(c)
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _accept_data(self):
        while not self.closed:
            try:
                s, _ = self.dat.accept()
            except OSError:
                return
            with self.lock:
                if not self.holder or self.state == "setup":    # one data connection, only while a host has the control
                    close(s)
                    continue
                old, self.data_sock = self.data_sock, None
                with self.q_has:                                # a new connection starts at a frame limit
                    self.q.clear()
                    self.q_bytes = 0
                s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
                info = self.capture_info(self.cap)
                self.data_sock = s
            close(old)
            self.event("data_connected", capture=info)
            threading.Thread(target=self._send_data, args=(s,), daemon=True).start()

    def _send_data(self, s):
        """Frames from the queue to the host. Small frames go together in one call."""
        try:
            while not self.closed and self.data_sock is s:
                with self.q_has:
                    if not self.q or self.linking:
                        self.q_has.wait(0.2)
                        continue
                    out, n = [], 0
                    while self.q and (not out or n + len(self.q[0]) <= 1 << 18):
                        b = self.q.popleft()
                        out.append(b)
                        n += len(b)
                    self.q_bytes -= n
                s.sendall(out[0] if len(out) == 1 else b"".join(out))
        except OSError:
            pass
        with self.lock:
            if self.data_sock is s:
                self.data_sock = None
        close(s)

    def _put(self, b, always=False):
        """False: thrown away. The DMA never waits for the network."""
        with self.q_has:
            if not self.data_sock or not always and (len(self.q) >= QUEUE_FRAMES or self.q_bytes + len(b) > QUEUE_BYTES):
                return False
            self.q.append(b)
            self.q_bytes += len(b)
            self.q_has.notify()
            return True

    def _write(self, c, m):
        try:
            with c["lock"]:
                c["sock"].sendall(json.dumps(m).encode() + b"\n")
        except OSError:
            pass

    def event(self, name, **k):
        with self.lock:
            to = list(self.clients)
        for c in to:
            self._write(c, dict(k, event=name))

    def changed(self):
        self.event("status", status=self.status())

    def _tick(self):
        while not self.closed:
            time.sleep(0.5)
            now = time.monotonic()
            with self.lock:
                if self.holder and now - self.holder_seen > CONTROL_S:
                    self.holder = None
                self.alone_since = None if self.holder else self.alone_since or now
                if self.state == "live" and self.alone_since and now - self.alone_since > LIVE_ALONE_S:
                    self.stop_flag = True
                if self.setup["valid"]:
                    self.reg_write("Hdr_Temperature", self.hw.temperature_raw() & 0xFFFF)
            self.changed()

    def _answer_search(self):
        while not self.closed:
            try:
                b, who = self.udp.recvfrom(2048)
                m = json.loads(b)
                if not isinstance(m, dict) or m.get("radar") != "who":
                    continue
                with self.lock:
                    a = dict(radar="here", board_id=self.board_id, board_id_source=self.id_source, board="4T4R, ZCU216", control_port=self.ports[0],
                             data_port=self.ports[1], bitstream=self.bitstream(), state=self.state, boot_id=self.boot_id, service=True,
                             controller=self.holder["name"] if self.holder else None)
                self.udp.sendto(json.dumps(a).encode(), who)
            except ValueError:
                continue
            except OSError:
                if self.closed:
                    return
                time.sleep(0.05)                                # Windows reports an answer nobody took

    def _serve(self, c):
        try:
            f0 = c["sock"].makefile("rb")
            while not self.closed:
                line = f0.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    break
                try:
                    m = json.loads(line)
                    if not isinstance(m, dict):
                        raise ValueError("not an object")
                except ValueError as e:
                    self._write(c, dict(id=None, ok=False, error=dict(code="bad_request", text=str(e))))
                    continue
                self._write(c, dict(self._answer(c, m), id=m.get("id")))
        except OSError:
            pass
        with self.lock:
            if c in self.clients:
                self.clients.remove(c)
        close(c["sock"])                                        # the control stays with the holder until its time limit

    def _answer(self, c, m):
        cmd = str(m.get("cmd"))
        try:
            f = getattr(self, "cmd_" + cmd, None)
            if not f:
                raise Refused("unknown_command", "Unknown command %s." % cmd)
            with self.lock:
                if self.holder is c:
                    self.holder_seen = time.monotonic()
                elif cmd not in OPEN:
                    raise Refused("no_control", "Another program controls the radar, or the control was lost.")
                if cmd in STAGE_CMDS and not self.stage:
                    raise Refused("no_stage", "This board has no stage.")
                if cmd in NEEDS_SETUP and self.state == "setup":
                    raise Refused("setup_running", "The board is being set up.")
                if cmd in NEEDS_SETUP and not self.setup["valid"]:
                    raise Refused("no_setup", "The board is not set up: no clock, no converters.")
            known = inspect.signature(f).parameters             # fields of a newer host are ignored
            r = f(c, **{k: v for k, v in m.items() if k in known and k not in ("id", "cmd", "c")})
            return dict(ok=True, result=r or {})
        except Refused as e:
            return dict(ok=False, error=dict(code=e.code, text=str(e)))
        except (TypeError, KeyError, ValueError) as e:
            return dict(ok=False, error=dict(code="bad_request", text=str(e)))
        except OSError as e:
            return dict(ok=False, error=dict(code="hardware", text=str(e)))

    # ------------------------------------------------------------------------------------------------ commands
    def cmd_hello(self, c, name="", protocol=0):
        c["name"] = str(name)
        ok, p = self.setup["valid"], self.profile
        return dict(protocol=PROTOCOL, runtime="radar_runtime", board_id=self.board_id, board_id_source=self.id_source, board_type="zcu216-4t4r",
                    board="4T4R, ZCU216", bitstream=self.bitstream(), register_map=self.map_id if ok else None, build=p["build"] if ok else None,
                    boot_id=self.boot_id, service_id=self.service_id, alignment=self.setup["alignment"], converters=self.setup.get("converters"),
                    header_version=p["header_version"] if ok else None, design=p["design"] if ok else None,
                    temperature=dict(scale=509.3140064 / 65536, offset=-280.23, unit="degC"), max_line=MAX_LINE, status=self.status())

    def cmd_status(self, c):
        return self.status()

    def cmd_keep_alive(self, c):
        pass

    def cmd_take_control(self, c, name=""):
        with self.lock:
            h = self.holder
            if h and h is not c and h["name"] != name and h in self.clients:
                raise Refused("in_use", "The radar is controlled by %s." % (h["name"] or "another program"))
            self.holder, self.holder_seen, self.alone_since = c, time.monotonic(), None
            c["name"] = str(name)
        self.changed()

    def cmd_release_control(self, c):
        with self.lock:
            self.holder = None
        self.changed()

    def _idle(self):
        if self.state != "idle":
            raise Refused("busy", "Not possible now: the radar is busy (%s)." % self.state)

    # ---- registers
    def cmd_read_registers(self, c, names=None):
        names = [n for n in (names or self.reg) if n in self.reg]
        with self.lock:
            self._must_be_set_up()
            return dict(registers={n: self._value(n) for n in names if "R" in self.reg[n]["access"]})

    def _must_be_set_up(self):
        """Under the lock, just before an access: without the bus clock it could hang the processor."""
        if not self.setup["valid"]:
            raise Refused("no_setup", "The board is not set up: no clock, no converters.")

    def _value(self, n):
        v = self.reg_read(n)
        if (self.reg[n]["initial"] or 0) < 0 or n in ("App_MotorEncodeLive", "App_MotorEncodeFreeze"):
            v -= (v >> 31) << 32                                # signed registers
        return v

    def cmd_write_set(self, c, name, registers):
        values = {}
        for n, v in registers.items():
            r = self.reg.get(n)
            if not r or "W" not in r["access"]:
                raise Refused("bad_register", "Register %s cannot be written." % n)
            if n in OWN or is_motor(n):
                raise Refused("bad_register", "Register %s belongs to the runtime." % n)
            if n == "Out_HeaderEn" and not v:
                raise Refused("bad_register", "The frame header stays on.")
            if n == "PhyCal_Delay" and v < 2:
                raise Refused("bad_register", "PhyCal_Delay is at least 2: with 0 and 1 the chip sees no echoes.")
            if isinstance(v, bool) or int(v) != v or not -(1 << (r["bits"] - 1)) <= v < 1 << r["bits"]:
                raise Refused("bad_register", "%s does not fit into %s (%d bits)." % (v, n, r["bits"]))
            values[n] = int(v)
        with self.lock:
            self._must_be_set_up()
            self._idle()
            for n, v in values.items():
                self.reg_write(n, v)
            back = {}
            for n, v in values.items():
                if "R" in self.reg[n]["access"]:
                    got, mask = self.reg_read(n), (1 << self.reg[n]["bits"]) - 1
                    if (got ^ v) & mask:
                        raise Refused("readback", "Register %s reads back a different value: %d written, %d read." % (n, v, got))
                back[n] = v
            return dict(registers=back)

    def cmd_write_register(self, c, name, value):
        return self.cmd_write_set(c, "single", {name: value})

    # ---- stage: not built
    def _no_moves(self, c):
        raise Refused("not_built", "This version of the runtime does not move a stage.")

    cmd_start_pass = cmd_pause = cmd_continue = cmd_go_bottom = cmd_finish_without_recording = cmd_confirm_end = _no_moves

    # ---- set-up
    def cmd_list_profiles(self, c):
        out, running = [], self.hw.running_bit()
        for p in self.store.profiles().values():
            why = p["why"] or self._other_image(p, running)
            out.append(dict(name=p["name"], text=p["text"], sample_clock_hz=p.get("sample_clock_hz"), usable=not why, why=why, reboot=False,
                            image=dict(file=p.get("bit"), sha256=p.get("sha256"), build=p.get("build"))))
        return dict(active=self.setup["profile"], startup=self.store.state["startup"], profiles=out)

    @staticmethod
    def _other_image(p, running):
        return "" if p["bit"] == running else "The board runs %s. Load %s from the PC with program_fpga.py first." % (running or "an unknown image", p["bit"])

    def cmd_apply_profile(self, c, name, redo="needed", startup=False):
        if redo not in ("needed", "all"):
            raise Refused("bad_request", "redo is needed or all.")
        with self.lock:
            if self.state not in ("idle", "no_setup"):
                raise Refused("busy", "The radar is in use.")
            return self._begin_setup(name, redo, bool(startup))

    def _begin_setup(self, name, redo, startup):
        p = self.store.profiles().get(name)
        if not p:
            if not self.clients:                                # at the start: say it in the status
                self.setup["error"] = dict(step="stop", code="unknown_profile", text="There is no profile %s." % name)
                return None
            raise Refused("unknown_profile", "There is no profile %s." % name)
        why = p["why"] or self._other_image(p, self.hw.running_bit())
        if why:
            if not self.clients:
                self.setup["error"] = dict(step="stop", code="not_usable", text=why)
                return None
            raise Refused("not_usable", why)
        clock = redo == "all" or not self.hw.clock_ok(p)
        if clock and self.stage and self.clients:               # a new clock loses the count of the encoder
            raise Refused("not_at_bottom", "The stage must be confirmed at the bottom before a new clock. This version cannot do that.")
        steps = ["stop"] + ["clock"] * clock + ["converters", "align", "check"]
        n = self.store.state["setup_id"] + 1
        self.store.save(setup_id=n)
        self.setup = dict(valid=False, profile=None, setup_id=n, sample_clock_hz=None, clock_locked=False, step="stop", error=None, alignment=None)
        self.state, self.reason, self.cap = "setup", "", None
        threading.Thread(target=self._set_up, args=(p, steps, startup), daemon=True).start()
        return dict(setup_id=n, steps=steps, reboot=False)

    def _set_up(self, p, steps, startup):
        result, settings, at = None, None, None
        try:
            for i, x in enumerate(steps):
                at = x
                with self.lock:
                    self.setup = dict(self.setup, step=x)
                self.event("setup_step", setup_id=self.setup["setup_id"], profile=p["name"], step=x, n=i + 1, of=len(steps))
                if x == "stop":
                    with self.lock:
                        s, self.data_sock = self.data_sock, None
                    close(s)
                elif x == "clock":
                    self.hw.set_clock(p)
                elif x == "converters":
                    settings = self.hw.set_converters(p)
                elif x == "align":
                    result = self.hw.align(p)
                elif x == "check":
                    self._check_design(p)
            n = self.store.state["alignments"] + 1
            self.store.save(alignments=n, **({"startup": p["name"]} if startup else {}))
            with self.lock:
                self.profile, self.cap_n = p, 0
                self.setup = dict(self.setup, valid=True, profile=p["name"], sample_clock_hz=p["sample_clock_hz"], clock_locked=True, step=None, converters=settings,
                                  alignment=dict(id="%s-%d" % (self.boot_id, n), count=n, status="ok", latency=result))
                self.state = "idle"
            self.event("setup_done", setup_id=self.setup["setup_id"], profile=p["name"], ok=True, setup=self.setup)
        except (StepError, OSError, ValueError) as e:
            code = getattr(e, "code", None) or dict(clock="clock_not_locked", converters="converter_failed", align="align_failed").get(at, "radar_not_answering")
            err = dict(step=at, code=code, text=str(e))
            with self.lock:
                self.setup = dict(self.setup, valid=False, step=None, error=err)
                self.state = "no_setup"
            self.event("setup_done", setup_id=self.setup["setup_id"], profile=p["name"], ok=False, failed_step=at, error=dict(code=code, text=str(e)), setup=self.setup)
        self.changed()

    def _check_design(self, p):
        if not self.hw.clock_ok(p):
            raise StepError("clock_not_locked", "The clock is not locked, so the radar design cannot be read.")
        got = self.reg_read("IPCore_Timestamp")
        if got != p["build"]:
            raise StepError("radar_not_answering", "The FPGA answers with build %d, the profile needs %d." % (got, p["build"]))
        self.reg_write("IPCore_Reset", 1)                       # capture number 0, all registers at a known start
        time.sleep(0.01)
        self.reg_write("IPCore_Enable", 1)
        for _ in range(100):
            if self.reg_read("RadarMat_Idle") & 1:
                return
            time.sleep(0.01)
        raise StepError("radar_not_answering", "The radar design does not become idle after its reset.")

    # ---- test of the network
    def cmd_link_test(self, c, bytes):
        n = int(bytes)
        if n % 8 or not 0 < n <= 256 << 20:
            raise Refused("bad_request", "Bytes: a multiple of 8, at most 256 MiB.")
        for _ in range(40):
            if self.data_sock:
                break
            time.sleep(0.05)
        with self.lock:
            if self.state not in ("idle", "no_setup"):
                raise Refused("busy", "The radar is in use.")
            s = self.data_sock
            if not s:
                raise Refused("no_data_connection", "The data connection is not open.")
            self.linking, state, self.state = True, self.state, "live"      # nothing else may start
        sent = 0
        try:
            s.settimeout(10)
            while sent < n:
                k = min(1 << 20, n - sent)
                s.sendall(pattern(sent // 8, k // 8))
                sent += k
                self.holder_seen = time.monotonic()
        except OSError:
            raise Refused("link_stalled", "The test data did not get through.") from None
        finally:
            try:
                s.settimeout(None)
            except OSError:
                pass
            with self.lock:
                self.linking, self.state = False, state
        return dict(sent=sent)

    # ------------------------------------------------------------------------------------------------ captures
    def cmd_start_capture(self, c, frames, host_tag):
        frames, tag = int(frames), int(host_tag)
        if frames < 0 or not 0 <= tag < 1 << 32:
            raise Refused("bad_request", "frames 0 or more, host_tag 32 bits.")
        with self.lock:
            self._must_be_set_up()
            self._idle()
            if not self.hw.clock_ok(self.profile):
                self._clock_lost()
                raise Refused("no_setup", "The clock has lost its lock. Set the board up again.")
            if self.reg_read("Scan_Mode"):
                raise Refused("bad_register", "Scan_Mode is not 0. Set the board up again.")
            v = {n: self.reg_read(n) for n in ("Acc_Num", "Out_DopplerNum", "Out_RangeNum", "Out_FrameStep", "RadarMat_ChIdx")}
            step, nd, d = max(1, v["Out_FrameStep"]), v["Out_DopplerNum"] or self.profile["design"]["doppler_fft"], self.profile["design"]
            cells = nd * min(v["Out_RangeNum"], d["range_bins"])
            size = max(576, 8 * self.profile.get("header_words", 14) + (64 * cells if v["RadarMat_ChIdx"] == 255 else 8 * ((cells + 1) // 2)))
            if "Snap_Mode" in self.reg and self.reg_read("Snap_Mode") & 3:
                size = 112 + 64 * d["range_bins"] * d["doppler_fft"]         # a raw record: one or two frames, up to the whole half of the RAM
            if frames * step >= 1 << 32:
                raise Refused("bad_request", "Too many frames.")
            period = max(1, v["Acc_Num"]) * d["doppler_fft"] * SYMBOL_S * step
            self.hw.dma_open(size)                              # rule R1: armed before the trigger
            try:
                self.reg_write("RadarMat_Trigger", 0)
                self.reg_write("Capture_Stop", 0)
                self.reg_write("Hdr_HostTag", tag)
                self.reg_write("RadarMat_FrameNum", frames * step)       # 0 = until Capture_Stop
                self.cap_n = (self.cap_n + 1) & 0xFFFF
                self.cap = dict(capture_number=self.cap_n, host_tag=tag, next_kept=0, chip_drops=0, running=True)
                self.state, self.reason, self.stop_flag = "live", "", False
                self.reg_write("RadarMat_Trigger", 1)
            except Exception:
                self.hw.dma_close()
                self.state = "idle"
                raise
            k = self.cap
        threading.Thread(target=self._capture, args=(k, period), daemon=True).start()
        return dict(capture_number=k["capture_number"], zero_mm=None)

    def cmd_stop(self, c):
        if self.state != "live" or self.linking:
            raise Refused("no_stop", "No capture is running.")
        self.stop_flag = True

    def _clock_lost(self):
        self.setup = dict(self.setup, valid=False, clock_locked=False, alignment=None,
                          error=dict(step="clock", code="clock_not_locked", text="The clock card has lost its lock."))
        self.state = "no_setup"

    def _capture(self, k, period):
        """Blocks of the DMA to the queue, until the end record. Every block is one packet (rule R2)."""
        limit = max(2.0, 5 * period)
        seen, lost, bad, errors, reason, total, stopping = 0, 0, 0, [], None, None, 0.0
        last = time.monotonic()
        try:
            while reason is None:
                b = self.hw.dma_next(0.1)
                now = time.monotonic()
                if self.stop_flag and not stopping:
                    with self.lock:
                        self.reg_write("Capture_Stop", 1)
                    stopping = now
                if b is None:
                    if now - last > limit:
                        reason = "dma_stalled" if seen else "no_frames"
                    continue
                last = now
                try:
                    h = parse_packet(b)
                    if not h["known"] or h["version"] < 4:
                        raise HeaderError("header version %d" % h["version"])
                    if len(b) < h["frame_bytes"]:
                        raise HeaderError("%d of %d bytes" % (len(b), h["frame_bytes"]))
                except HeaderError as e:
                    bad += 1
                    if len(errors) < 5:
                        errors.append("damaged packet: %s" % e)
                    continue
                if h["host_tag"] != k["host_tag"] or h["capture_number"] != k["capture_number"]:
                    if len(errors) < 5:
                        errors.append("packet of capture %d, tag %d" % (h["capture_number"], h["host_tag"]))
                    if h["host_tag"] == k["host_tag"]:          # the chip counts differently: take its number from now on
                        self.cap_n, reason = h["capture_number"], "chip_error"
                    continue
                with self.lock:
                    k["chip_drops"], k["next_kept"] = h["chip_drops"], h["kept_number"] + (not h["end_record"])
                if h["end_record"]:
                    total = h["kept_number"]
                    self._put(b[:h["frame_bytes"]], True)
                    reason = "chip_error" if h["ended_by_error"] else "stopped" if h["ended_by_stop"] else "done"
                else:
                    seen += 1
                    if not self._put(b[:h["frame_bytes"]]):
                        lost += 1
                        self.runtime_drops += 1
        except OSError as e:
            reason = "dma_stalled"
            errors.append(str(e))
        with self.lock:
            try:
                if total is None:                               # no end record: make sure that nothing transmits
                    self.reg_write("Capture_Stop", 1)
                    end = time.monotonic() + 2
                    while not self.reg_read("RadarMat_Idle") & 1 and time.monotonic() < end:
                        time.sleep(0.01)
                    if not self.reg_read("RadarMat_Idle") & 1:
                        errors.append("the radar did not stop; its design was reset")
                        self.reg_write("IPCore_Reset", 1)       # the registers are gone: the host must see it
                        self.setup = dict(self.setup, valid=False, alignment=None, error=dict(step="check", code="radar_not_answering", text="The radar did not stop and was reset."))
                flags = self.reg_read("Out_ErrFlags")           # rule R4
                if flags:
                    errors.append("Out_ErrFlags 0x%X" % flags)
                    reason = "chip_error" if reason in ("done", "stopped") else reason
                self.reg_write("RadarMat_Trigger", 0)
                self.reg_write("Capture_Stop", 0)
            except OSError as e:
                errors.append(str(e))
            self.hw.dma_close()
            k["running"] = False
            self.state = "idle" if self.setup["valid"] else "no_setup"
        self.event("capture_ended", capture_number=k["capture_number"], host_tag=k["host_tag"], total=total, chip_drops=k["chip_drops"],
                   runtime_drops=lost, reason=reason, errors=errors, stage=self.status()["stage"])
        self.changed()

    def close(self):
        self.stop_flag = True
        end = time.monotonic() + 3
        while self.state == "live" and time.monotonic() < end:
            time.sleep(0.02)
        self.closed = True
        with self.lock:
            socks = [self.ctl, self.dat, self.data_sock, self.udp] + [c["sock"] for c in self.clients]
        for s in socks:
            close(s)
        self.hw.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Runtime server of the ZCU216 radar")
    ap.add_argument("--fake", action="store_true", help="no hardware: a chip model with the XM650 loopback card")
    ap.add_argument("--folder", help="settings; default /mnt/radar, with --fake a new folder")
    ap.add_argument("--host", default=None, help="address to listen on; default all, with --fake 127.0.0.1")
    ap.add_argument("--control-port", type=int, default=CONTROL_PORT)
    ap.add_argument("--data-port", type=int, default=DATA_PORT)
    ap.add_argument("--find-port", type=int, default=FIND_PORT)
    a = ap.parse_args(argv)
    if a.fake:
        import tempfile
        import hw_fake
        folder = a.folder or hw_fake.make_folder(tempfile.mkdtemp(prefix="radar_fake_"))
        hw = hw_fake.FakeHw()
    else:
        import hw_board
        folder = a.folder or "/mnt/radar"
        hw = hw_board.BoardHw()
    r = Runtime(hw, folder, a.host if a.host is not None else "127.0.0.1" if a.fake else "", (a.control_port, a.data_port), a.find_port)
    print("radar runtime: board %s, control %d, data %d, %s, settings %s" % (r.board_id, r.ports[0], r.ports[1], "stage fitted (not moved by this version)" if r.stage else "no stage", folder), flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        r.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
