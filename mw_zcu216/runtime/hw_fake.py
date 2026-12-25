"""The board without hardware, for tests on a PC: registers, DMA and set-up steps as in hw_board.py, and a small model of the
window_if design with the XM650 loopback card (../hw_ref/XM650_loopback_card.md).

Model: TX1-RX4, TX2-RX3, TX3-RX2 and TX4-RX1 carry the signal, the other 12 pairs only noise. The range cell follows
PhyCal_Delay. It is no proof of the chip or of the converters: it proves the server and the scripts.

faults: name -> how often. stall (DMA stops), silent (no frame at all), chip_drop, damage, no_end, err_flags, wrong_number,
dead_register, clock, converters, align, check"""
import array
import json
import math
import os
import random
import struct
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD, BIT = 2612230000, "window_if_fake.bit"
LOOP_DELAY = 128.3                                   # samples, DAC to ADC, invented
SYMBOL_S = 768 / 491.52e6
RX_OF_TX = (3, 2, 1, 0)
DESIGN = dict(samples_per_clock=2, doppler_fft=128, range_bins=64, symbol_samples=768)


def make_folder(folder, stage="none", startup=None):
    """Settings as on the SD card, for the fake board."""
    for name, text in (("245.76", "Radar, 3.35 GHz"), ("loopback", "Loopback card XM650, 4.65 GHz")):
        d = os.path.join(folder, "profiles", name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "profile.json"), "w") as f:
            json.dump(dict(text=text, sample_clock_hz=491520000, refclk_mhz=245.76, bit=BIT, build=BUILD, bitstream="window_if", design=DESIGN,
                           header_version=4, clock="clock.cfg", converters="converters.cfg", mts={}), f)
        for x in ("clock.cfg", "converters.cfg"):
            open(os.path.join(d, x), "w").close()
    if stage:
        with open(os.path.join(folder, "stage.json"), "w") as f:
            json.dump({"stage": stage}, f)
    if startup:
        with open(os.path.join(folder, "state.json"), "w") as f:
            json.dump({"startup": startup}, f)
    return folder


def header(r, kept, frame, n_dop, n_range, ticks, end=0, flags2=0, planned=0, drops=0, last=0, first=0, dropped=0, number=1):
    """Header v4 with the fields the runtime and the host use."""
    size = max(576, 112 + 64 * n_dop * n_range)
    b = bytearray(112)
    enc = random.randrange(-1 << 31, 1 << 31)               # nothing is connected to the encoder input
    struct.pack_into("<IHBBIHHQiiHBBBBBBhHHHIHHHHHH", b, 0, 0x52444852, 4, 14, 1 | first << 1 | last << 2 | dropped << 3, frame, number, 0, ticks, enc, enc,
                     r["Acc_Num"], 7 | 6 << 4, (r["Acc_Flip"] & 3) << 6, (r["RangeWin_Type"] & 1) << 7, r["Out_FrameStep"] & 15 | (r["Window_Index"] & 15) << 4,
                     r["RadarMat_ChIdx"] & 255, 3, -(n_dop // 2), n_dop, r["Out_RangeStart"], n_range, 0, 0, 0, 0, min(drops, 65535), 0, r["Hdr_Temperature"])
    struct.pack_into("<4BHHIBBHH", b, 64, 1, 1, 1, 1, 0, 0, 0xFFFFFFFF, 255, 0, 0, r["Cal_Id"])
    struct.pack_into("<BBIIIIII", b, 82, flags2 | end, 0x80, r["Hdr_HostTag"], kept, planned, size, drops, 0)
    struct.pack_into("<I", b, 108, zlib.crc32(bytes(b[:108])))
    return b


def cells(r, n_dop, n_range, seed, rx_of_tx=RX_OF_TX):
    """Cells of one frame, all 16 channels. Channel = 4 rx + tx; two channels in each 64-bit word, the first one at the top."""
    rnd = random.Random(seed)
    noise = [int(rnd.gauss(0, 6)) for _ in range(8191)]
    n = n_range * n_dop * 32
    a = array.array("h", (noise * (n // 8191 + 1))[:n])
    x0 = LOOP_DELAY - r["PhyCal_Delay"] * 2 - 64 * (r["Window_Index"] & 7)
    for tx, rx in enumerate(rx_of_tx):
        ch, x = 4 * rx + tx, x0 + 0.1 * tx
        for k in range(n_range):
            d = k + r["Out_RangeStart"] - x
            if abs(d) >= 4:
                continue
            g = min(8000, 1000 * (r["TxIntGain_Ch%d" % tx] & 255)) * 0.5 * (1 + math.cos(math.pi * d / 4)) * (1 if abs(d) < 1e-9 else math.sin(math.pi * d) / (math.pi * d))
            for v, w in ((0, 1.0), (-1, -0.43), (1, -0.43)):
                j = n_dop // 2 + v
                if 0 <= j < n_dop:
                    i = 32 * (k * n_dop + j) + 4 * (ch // 2) + (3 if ch % 2 == 0 else 1)
                    a[i] = int(g * w * math.cos(0.7 * tx))
                    a[i - 1] = int(g * w * math.sin(0.7 * tx))
    return a.tobytes()


class FakeHw:
    def __init__(self, speed=1.0):
        with open(os.path.join(HERE, "register_map.json"), encoding="utf-8") as f:
            self.map = json.load(f)
        self.pairs, self.shift = RX_OF_TX, 0.0
        self.converters = dict(dac_zone=2, adc_zone=2, adc_calibration=2, dac_inverse_sinc=0)
        self.leak = False                                     # the transmitter goes on after a stop
        self.mirrored = False                                 # the converters turn the spectrum around
        self.speed, self.faults, self.written = speed, {}, []       # written: every register name ever written, for the tests
        self.name = {int(r["address"], 0): r["name"] for r in self.map}
        self.lock, self.blocks, self.has = threading.RLock(), [], threading.Condition()
        self.clock, self.open, self.number, self.run, self.t0 = True, False, 0, None, time.time()
        self._defaults()

    def fault(self, x):
        n = self.faults.get(x, 0)
        if n:
            self.faults[x] = n - 1
        return n > 0

    def _defaults(self):
        self.r = {x["name"]: (x["initial"] or 0) for x in self.map}
        self.r["IPCore_Timestamp"], self.r["RadarMat_Idle"] = BUILD, 1

    # ---- the board
    def identity(self):
        return "fake-0001", "dna"

    def boot_id(self):
        return "%08x" % (int(self.t0) & 0xFFFFFFFF)

    def running_bit(self):
        return BIT

    def temperature_raw(self):
        return 42000

    def clock_ok(self, p):
        return self.clock

    def set_clock(self, p):
        self._step("clock", "clock_not_locked", "The clock card did not lock.")
        self.clock = True

    def set_converters(self, p):
        self._step("converters", "converter_failed", "A converter did not start.")
        return {k: [v] * 16 for k, v in self.converters.items()}

    def align(self, p):
        self._step("align", "align_failed", "MTS status 4.")
        return dict(adc=[128] * 4, dac=[128] * 4)

    def _step(self, x, code, text):
        from radar_runtime import StepError
        time.sleep(0.05)
        if self.fault(x):
            raise StepError(code, text)

    # ---- registers
    def read(self, address):
        assert self.clock, "register access without the bus clock"
        with self.lock:
            n = self.name[address]
            if n == "IPCore_Timestamp" and self.fault("check"):
                return 0
            if n == "App_MotorEncodeLive":
                return random.randrange(1 << 32)
            return self.r[n] & 0xFFFFFFFF

    def write(self, address, value):
        assert self.clock, "register access without the bus clock"
        n = self.name[address]
        with self.lock:
            self.written.append(n)
            if n == "IPCore_Reset":
                if value & 1:
                    self.run, self.number = None, 0
                    self._defaults()
                return
            old, self.r[n] = self.r[n], value
            if n == "Cal_Id" and self.faults.get("dead_register"):
                self.r[n] = value & 0xFF
            if n == "RadarMat_Trigger" and value & 1 and not old & 1 and self.r["IPCore_Enable"]:
                self.number = (self.number + (8 if self.fault("wrong_number") else 1)) & 0xFFFF
                self.r["RadarMat_Idle"], self.r["Out_ErrFlags"], self.r["Frame_DropCnt"] = 0, 0, 0
                self.run = token = object()
                threading.Thread(target=self._chip, args=(token, dict(self.r)), daemon=True).start()

    # ---- DMA
    def dma_open(self, size):
        with self.has:
            self.blocks, self.open, self.size = [], True, size

    def dma_next(self, timeout):
        with self.has:
            if not self.blocks:
                self.has.wait(timeout)
            b = self.blocks.pop(0) if self.blocks else None
            self.has.notify_all()
            return b

    def dma_close(self):
        with self.has:
            self.open = False

    def close(self):
        self.run = None

    def _push(self, b):
        """False: no block is free (8 blocks), the chip drops the whole frame. The sleep of a PC is coarse (15 ms on Windows), so
        frames come here in bursts which the chip does not make: wait up to 0.5 s for a block before that."""
        with self.has:
            self.has.wait_for(lambda: not self.open or len(self.blocks) < 8, 0.5)
            if not self.open or len(self.blocks) >= 8:
                return False
            assert len(b) <= self.size, "a frame of %d bytes in blocks of %d" % (len(b), self.size)
            self.blocks.append(bytes(b))
            self.has.notify_all()
            return True

    def _record(self, me, r):
        """Raw record, mode 1: the DAC words and the ADC words of the same clocks. Needs numpy; the samples are random numbers."""
        import numpy as np
        rx, tx = bool(r["Snap_Mask"] & 15), bool(r["Snap_Mask"] >> 4 & 15)
        per = 256 if rx and tx else 512                      # samples of a stream in one range bin
        bins = min(128, max(1, -(-r["Snap_Len"] // per)))
        n, rnd = bins * per, np.random.default_rng(self.number)
        f = np.fft.fftfreq(n + 1024)
        s = np.fft.fft(rnd.normal(size=(4, n + 1024)) + 1j * rnd.normal(size=(4, n + 1024))) * (abs(f) < 0.42)
        g = np.array([[r["TxIntGain_Ch%d" % k] & 255] for k in range(4)])
        clip = lambda z: np.clip(np.round(np.stack([z.real, z.imag], -1)), -32768, 32767).astype("<i2")
        out = np.fft.ifft(s) * 60 * g
        if r["Snap_Start"] == 0 and not self.leak:
            out[:, :1024] = 0                                 # the transmitter starts with the first sample of the record
        if self.converters["dac_zone"] == 1:                  # normal mode of the DAC at 4404 to 4896 MHz: sinc roll-off towards the sampling rate
            loss = abs(np.sinc((4650 + f * 491.52) / 4915.2))
        else:
            loss = 1.0
        at = np.array([[LOOP_DELAY + self.shift + 0.1 * k] for k in range(4)])
        back = np.empty_like(out)
        back[list(self.pairs)] = np.fft.ifft(np.fft.fft(out) * np.exp(-2j * np.pi * f * at) * loss) * 0.2
        if self.mirrored:
            back = back.conj()
        back += rnd.normal(scale=3, size=back.shape) + 1j * rnd.normal(scale=3, size=back.shape)
        z = np.concatenate([clip(back[:, 1024:])] * rx + [clip(out[:, 1024:])] * tx)
        k = 2 if rx and tx else 4                            # samples of a stream in a cell; in a word the first is on top, I above Q
        w = z.reshape(len(z), -1, k // 2, 2, 2)[:, :, :, ::-1, ::-1].transpose(1, 0, 2, 3, 4).tobytes()
        self._push_record(me, r, w, bins, 15 * rx | 240 * tx | 1 << 9)

    def _push_record(self, me, r, w, bins, info):
        kept = 0

        def head(nb, end):
            b = header(r, kept, kept, 128, nb, 1000 + kept, end=end, planned=1, number=self.number)
            struct.pack_into("<I", b, 0, 0x504E5352)
            struct.pack_into("<HB", b, 32, info, 7)
            struct.pack_into("<HI", b, 46, nb, r["Snap_Start"])
            struct.pack_into("<I", b, 108, zlib.crc32(bytes(b[:108])))
            return bytes(b)
        for a in range(0, bins, 64):
            nb = min(64, bins - a)
            self._push((head(nb, 0) + w[a * 8192:(a + nb) * 8192]).ljust(576, b"\0"))
            kept += 1
        self._push(head(0, 1).ljust(576, b"\0"))
        with self.lock:
            if self.run is me:
                self.r["RadarMat_Idle"] = 1

    @staticmethod
    def _damaged(b):
        return b[:90] + bytes([b[90] ^ 16]) + b[91:]

    # ---- the chip
    def _chip(self, me, r):
        nd, nr, step, total = r["Out_DopplerNum"] or 128, min(r["Out_RangeNum"], 64), max(1, r["Out_FrameStep"]), r["RadarMat_FrameNum"]
        if r["Snap_Mode"] & 3:
            return self._record(me, r)
        period = max(1, r["Acc_Num"]) * 128 * SYMBOL_S * step
        bodies = [cells(r, nd, nr, i, self.pairs) for i in range(8)]
        planned = -(-total // step)
        kept = drops = dropped = 0
        first, silent, number = 1, self.fault("silent"), self.number
        start, base = time.monotonic(), int((time.time() - self.t0) * 491.52e6)
        stop = False
        while not planned or kept < planned:
            d = start + (kept + 1) * period / self.speed - time.monotonic()
            while d > 0 and self.run is me:
                time.sleep(min(d, 0.05))
                d = start + (kept + 1) * period / self.speed - time.monotonic()
            if self.run is not me:
                return
            r["Hdr_Temperature"] = self.r["Hdr_Temperature"]
            b = header(r, kept, kept * step, nd, nr, base + int((kept + 1) * period * 491.52e6), planned=planned, drops=drops, first=first, dropped=dropped, number=number,
                       last=int(planned and kept == planned - 1))
            b = (bytes(b) + bodies[kept % 8]).ljust(576, b"\0")
            if self.faults.get("stall") or silent:
                pass
            elif self.fault("chip_drop") or not self._push(self._damaged(b) if self.fault("damage") else b):
                drops, dropped = drops + 1, 1
            else:
                first = dropped = 0
            kept += 1
            if self.r["Capture_Stop"] & 1:
                stop = True
                break
        if self.run is not me:
            return
        if not (self.fault("no_end") or silent or self.fault("stall")):
            e = bytes(header(r, kept, kept * step, nd, 0, base + int(kept * period * 491.52e6), end=1, flags2=(4 if stop else 0) | (0 if planned else 2), planned=planned, drops=drops, number=number)).ljust(576, b"\0")
            while not self._push(e) and self.run is me and self.open:
                time.sleep(0.001)
        with self.lock:
            if self.run is me:
                self.r["Frame_DropCnt"], self.r["RadarMat_Idle"] = drops, 1
                if self.fault("err_flags"):
                    self.r["Out_ErrFlags"] = 2
