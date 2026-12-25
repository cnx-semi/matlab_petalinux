"""Access to the real ZCU216 for radar_runtime.py: registers, DMA, clock and converters, identity. Runs on the board as root.

NOT YET RUN ON A BOARD. What has to be shown there first: BRINGUP.md, stage 5.

    registers   /dev/mem at 0xA0000000, 64 KB, uncached. Only after the clock was seen locked: without the bus clock an access
                can hang the processor. radar_runtime.py asks clock_ok() first
    DMA         the board's own libiio, local context, device ...s2mm0 (name taken from DataLogging, to be checked with the radar
                image). One block holds one packet; its length is what iio_buffer_refill returns
    clock, converters, MTS   rftool, by board_setup.py. rftool serves one client: MATLAB must be disconnected"""
import ctypes
import glob
import mmap
import os
import subprocess
import time

from board_setup import LMK, Rftool, RftoolError, clock_from_registers, parse_mts, tiles_from_status

BASE, SPAN = 0xA0000000, 0x10000
BLOCKS = 8                                                  # rule R3: more than the refill takes; at most 16 MiB each
MAX_BLOCK = 16 << 20
ETIMEDOUT = 110


def step_error(code, text):
    from radar_runtime import StepError
    return StepError(code, text)


def first_line(path):
    try:
        with open(path) as f:
            return f.readline().strip()
    except OSError:
        return ""


class Dma:
    """s2mm through libiio (C interface)."""

    def __init__(self):
        c = self.c = ctypes.CDLL("libiio.so.0", use_errno=True)
        p, u = ctypes.c_void_p, ctypes.c_uint
        for name, res, args in (("iio_create_local_context", p, []), ("iio_context_get_devices_count", u, [p]), ("iio_context_get_device", p, [p, u]),
                                ("iio_context_set_timeout", ctypes.c_int, [p, u]), ("iio_device_get_name", ctypes.c_char_p, [p]),
                                ("iio_device_get_channels_count", u, [p]), ("iio_device_get_channel", p, [p, u]), ("iio_channel_enable", None, [p]),
                                ("iio_device_set_kernel_buffers_count", ctypes.c_int, [p, u]), ("iio_device_get_sample_size", ctypes.c_ssize_t, [p]),
                                ("iio_device_create_buffer", p, [p, ctypes.c_size_t, ctypes.c_bool]), ("iio_buffer_refill", ctypes.c_ssize_t, [p]),
                                ("iio_buffer_start", p, [p]), ("iio_buffer_destroy", None, [p]), ("iio_context_destroy", None, [p])):
            f = getattr(c, name)
            f.restype, f.argtypes = res, args
        self.ctx = c.iio_create_local_context()
        if not self.ctx:
            raise OSError("libiio gives no local context")
        devs = [c.iio_context_get_device(self.ctx, i) for i in range(c.iio_context_get_devices_count(self.ctx))]
        names = [(c.iio_device_get_name(d) or b"").decode() for d in devs]
        found = [d for d, n in zip(devs, names) if "s2mm" in n]
        if len(found) != 1:
            raise OSError("one s2mm device expected, the board has: %s" % ", ".join(names))
        self.dev, self.buf = found[0], None

    def open(self, size):
        self.close()
        size = (size + 4095) // 4096 * 4096
        if size > MAX_BLOCK:
            raise OSError("frames of %d bytes do not fit into one DMA transfer" % size)
        c = self.c
        for i in range(c.iio_device_get_channels_count(self.dev)):
            c.iio_channel_enable(c.iio_device_get_channel(self.dev, i))
        c.iio_context_set_timeout(self.ctx, 100)
        c.iio_device_set_kernel_buffers_count(self.dev, BLOCKS)
        self.buf = c.iio_device_create_buffer(self.dev, size // c.iio_device_get_sample_size(self.dev), False)
        if not self.buf:
            raise OSError(ctypes.get_errno(), "the DMA buffer cannot be made")

    def next(self):
        """One packet as bytes, None after 0.1 s without one. The copy is needed: the next call gives the block back."""
        n = self.c.iio_buffer_refill(self.buf)
        if n == -ETIMEDOUT:
            return None
        if n < 0:
            raise OSError(-n, "DMA: %s" % os.strerror(-n))
        return ctypes.string_at(self.c.iio_buffer_start(self.buf), n)

    def close(self):
        if self.buf:
            self.c.iio_buffer_destroy(self.buf)
            self.buf = None


class BoardHw:
    def __init__(self):
        fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
        try:
            self.mem = mmap.mmap(fd, SPAN, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=BASE)
        finally:
            os.close(fd)
        self.word = (ctypes.c_uint32 * (SPAN // 4)).from_buffer(self.mem)       # one 32-bit access for each value
        self.dma, self.ams = None, None
        for d in glob.glob("/sys/bus/iio/devices/iio:device*"):
            if first_line(d + "/name") == "ams":
                t = sorted(glob.glob(d + "/in_temp0*_raw"))
                self.ams = t[0] if t else None

    # ---- registers
    def read(self, address):
        return self.word[address // 4]

    def write(self, address, value):
        self.word[address // 4] = value

    # ---- DMA
    def dma_open(self, size):
        if not self.dma:
            self.dma = Dma()
        self.dma.open(size)

    def dma_next(self, timeout):
        return self.dma.next()

    def dma_close(self):
        if self.dma:
            self.dma.close()

    # ---- identity
    def identity(self):
        """The number inside the chip (device DNA, 96 bits), or the MAC address when it cannot be read."""
        for p in glob.glob("/sys/bus/nvmem/devices/zynqmp-nvmem*/nvmem"):
            try:
                with open(p, "rb") as f:
                    f.seek(0x0C)
                    b = f.read(12)
                if len(b) == 12 and b.strip(b"\0") and b.strip(b"\xff"):
                    return b[::-1].hex(), "dna"
            except OSError:
                pass
        return first_line("/sys/class/net/eth0/address").replace(":", "") or "unknown", "mac"

    def boot_id(self):
        return first_line("/proc/sys/kernel/random/boot_id")[:8]

    def running_bit(self):
        try:
            return os.path.basename(subprocess.check_output(["fw_printenv", "-n", "bitstream_image"], timeout=5).decode().strip())
        except (OSError, subprocess.SubprocessError):
            return ""

    def temperature_raw(self):
        try:
            return int(first_line(self.ams)) if self.ams else 0
        except ValueError:
            return 0

    # ---- clock and converters
    def clock_ok(self, p):
        try:
            rf = Rftool(timeout=3.0)
        except OSError as e:
            raise OSError("rftool cannot be reached: %s" % e)
        try:
            if rf.numbers("ClkBoardPresent")[-1] != 1:
                return False
            ref, _, _, pll2 = clock_from_registers(lambda a: rf.numbers("rfclkReadReg 0 %d %d" % (LMK, a))[-1])
            return pll2 is True and abs(ref - p["refclk_mhz"]) < 0.001
        except RftoolError:
            return False
        finally:
            rf.close()

    def _run(self, p, key, code):
        rf = Rftool()
        try:
            with open(os.path.join(p["folder"], p[key]), encoding="utf-8-sig") as f:
                for n, line in enumerate(f, 1):
                    line = line.strip()
                    if line == "PAUSE":
                        time.sleep(1)
                    elif line and not line.startswith("#"):
                        try:
                            rf.cmd(line)
                        except RftoolError as e:
                            raise step_error(code, "%s line %d: %s" % (p[key], n, e))
            if key == "converters":
                time.sleep(2)                               # as MATLAB: until the PLLs of the tiles are locked
            return tiles_from_status(rf.numbers("GetIPStatus")) if key == "converters" else None
        finally:
            rf.close()

    def set_clock(self, p):
        if not p.get("clock"):
            raise step_error("clock_not_locked", "The clock is not the one of this profile, and the profile has no clock file.")
        self._run(p, "clock", "clock_missing")
        if not self.clock_ok(p):
            raise step_error("clock_not_locked", "The clock card did not lock to %.3f MHz." % p["refclk_mhz"])

    def set_converters(self, p):
        bad = [n for n, en, state, power, pll in self._run(p, "converters", "converter_failed") if en and not (state == 15 and power == 1 and pll == 1)]
        if bad:
            raise step_error("converter_failed", "Not ready: %s." % ", ".join(bad))
        got = self.converters()
        wrong = ["%s is %s, needed %s" % (k, got[k], v) for k, v in p.get("expect", {}).items() if set(got[k]) != {v}]
        if wrong:
            raise step_error("converter_failed", "Wrong setting: %s." % "; ".join(wrong))
        return got

    def converters(self):
        """What is in force in the 16 DACs and 16 ADCs. Zone: 1 odd, 2 even. Calibration mode 2 is also shown for the automatic mode."""
        rf, all16 = Rftool(), [(t, b) for t in range(4) for b in range(4)]
        try:
            return dict(dac_zone=[rf.numbers("GetNyquistZone 1 %d %d" % x)[-1] for x in all16], adc_zone=[rf.numbers("GetNyquistZone 0 %d %d" % x)[-1] for x in all16],
                        adc_calibration=[rf.numbers("GetCalibrationMode %d %d" % x)[-1] for x in all16],
                        dac_inverse_sinc=[rf.numbers("GetInvSincFIR %d %d" % x)[-1] for x in all16])
        finally:
            rf.close()

    def align(self, p):
        rf, out = Rftool(), {}
        try:
            for name, kind in (("dac", 1), ("adc", 0)):     # MATLAB's order
                want = p["mts"].get(name, -1)
                try:
                    m = parse_mts(rf.cmd("MultiConverter_Sync %d %d 15" % (kind, want)))
                except RftoolError as e:
                    raise step_error("align_failed", str(e))
                if m["status"]:
                    raise step_error("align_failed", "The converters could not be aligned (%s, MTS status %d)." % (name.upper(), m["status"]))
                if want >= 0 and m["target"] != want:
                    raise step_error("latency_wrong", "%s latency target %d instead of %d." % (name.upper(), m["target"], want))
                out[name] = m["latency"]
        finally:
            rf.close()
        if p.get("after_align"):
            self._run(p, "after_align", "align_failed")
        return out

    def close(self):
        self.dma_close()
