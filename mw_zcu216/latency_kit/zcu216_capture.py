"""DataLogging capture design (OFDM_Radar_ADI_RFFE, platform RFDC_IF16Ch_2DDR_RAM_RF60G) from Python.

A port of the MATLAB host functions in lib-prime-radar, same register writes in the same order:
    MemCtrl     simhdl-main/simhdl-ddr/+mem_interface/MemCtrlInterface.m        (Run, WriteConfig, WaitComplete, Stop)
    MemCommon   simhdl-main/simhdl-ddr/+mem_interface/MemCommonCtrlInterface.m  (WrRd Run, Stop)
    MemMux      OFDM_Radar_ADI_RFFE_HW/+app/MemMuxInterface.m                   (Run)
    Capture.write_sig        application/common/+host_mem/write_txframe_to_mem.m (+ assemble_txframe_sig packing)
    Capture.read_sig         application/common/+host_mem/read_rxraw_from_mem.m  (+ rxframe_to_rawsample, rawsample_to_sigarray)
    Capture.repeat_transmit_record   application/common/+sig_record/repeat_transmit_record.m
Register offsets: regmap_datalogging.json (made from +hwgen_interface/reg_setup.m). Platform numbers:
platform_params.json (exported by loopback_latency_run.m in dry-run mode from model_init + hw_interface_init).

Sample layout on the DMA (64-bit words): per sample instant, I and Q of channel 1, I and Q of channel 2, ... as
int16; four int16 per word, the first one in the most significant bits.
"""
import json
import os
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REGMAP = json.load(open(os.path.join(HERE, "regmap_datalogging.json")))
PARAMS = json.load(open(os.path.join(HERE, "platform_params.json")))

WR_SRC_ADC_TO_MEM, WR_SRC_MM2S_TO_MEM, WR_SRC_PATT_TO_MEM = 0, 1, 2      # enum WR_SRC
RD_SRC_MEM_TO_DAC, RD_SRC_MEM_TO_S2MM = 0, 1                             # enum RD_SRC
MEMTYPE_DDR, MEMTYPE_RAM = True, False                                   # enum MEMTYPE


# --------------------------------------------------------------------------------------------------- packing
def pack_words(x):
    """(N x nch) complex int16-valued array -> 64-bit DMA words (as axi_dma.assemble_txframe_sig)."""
    x = np.asarray(x)
    v = np.empty(x.shape + (2,), dtype=np.int16)
    v[..., 0] = np.real(x)
    v[..., 1] = np.imag(x)
    seq = v.reshape(-1)                                  # sample-major: s0 c0 I,Q, s0 c1 I,Q, ...
    assert seq.size % 4 == 0
    return np.ascontiguousarray(seq.reshape(-1, 4)[:, ::-1]).view("<u8").reshape(-1)


def unpack_words(words, nch):
    """64-bit DMA words -> (N x nch) complex int16-valued array (as rxframe_to_rawsample + rawsample_to_sigarray)."""
    seq = np.ascontiguousarray(np.asarray(words, dtype="<u8")).view("<i2").reshape(-1, 4)[:, ::-1].reshape(-1)
    v = seq.reshape(-1, nch, 2).astype(np.float64)
    return v[..., 0] + 1j * v[..., 1]


def ceil_align(n, a):
    return -(-n // a) * a


def floor_align(n, a):
    return (n // a) * a


# ------------------------------------------------------------------------------------------------- registers
class Regs:
    def __init__(self, fpga, regmap=REGMAP, log=None):
        self.fpga, self.map, self.log = fpga, regmap["registers"], log

    def write(self, name, value):
        r = self.map[name]
        assert r["dir"] == "IN", f"{name} is read-only"
        self.fpga.write_reg(r["offset"], int(value))
        if self.log:
            self.log(f"  W {name:22s} 0x{r['offset']:03X} = {int(value)}")

    def read(self, name):
        return self.fpga.read_reg(self.map[name]["offset"])


class MemCtrl:
    """mem_interface.MemCtrlInterface (one direction of DDR or Ram)."""

    def __init__(self, regs, mem_type, direction, frame_length, mem_depth, timeout=30.0):
        self.r, self.p = regs, mem_type + direction        # e.g. "DDRWr", "RamRd"
        self.mem_type = mem_type
        self.FrameLength, self.MemDepth, self.timeout = frame_length, mem_depth, timeout
        self.StartAddress, self.BuffSize, self.FrameIteration, self.FrameDelay, self.FIFOBypass = 0, 0, 0, 0, False

    def validate(self):
        assert self.StartAddress >= 0 and self.BuffSize > 0 and self.FrameLength > 0
        assert self.BuffSize % self.FrameLength == 0, "BuffSize not aligned by FrameLength"
        assert self.FrameIteration >= 0 and self.FrameDelay >= 0

    def run(self):
        self.stop()
        self.write_config()
        self.r.write(self.p + "_Trigger", 1)
        self.r.write(self.p + "_Trigger", 0)
        return not self.r.read(self.p + "_Idle")

    def write_config(self):
        self.r.write(self.p + "_StartAddress", self.StartAddress)
        self.r.write(self.p + "_BuffSize", self.BuffSize)
        self.r.write(self.p + "_FrameLength", self.FrameLength)
        self.r.write(self.p + "_FrameIteration", self.FrameIteration)
        if self.mem_type == "DDR":
            self.r.write(self.p + "_FrameDelay", self.FrameDelay)
            self.r.write(self.p + "_FIFOBypass", int(bool(self.FIFOBypass)))

    def wait_complete(self, timeout=None):
        t0 = time.time()
        while not self.r.read(self.p + "_Idle"):
            if time.time() - t0 > (timeout or self.timeout):
                raise TimeoutError(f"{self.p}_Idle still 0 after {timeout or self.timeout} s")

    def stop(self):
        self.r.write(self.p + "_Reset", 1)
        self.wait_complete()
        self.r.write(self.p + "_Reset", 0)


class MemCommon:
    """mem_interface.MemCommonCtrlInterface (WrRd of DDR or Ram)."""

    def __init__(self, regs, mem_type, wr, rd, timeout=30.0):
        self.r, self.t, self.wr, self.rd, self.timeout = regs, mem_type, wr, rd, timeout

    def stop(self):
        self.r.write(self.t + "WrRd_Reset", 1)
        t0 = time.time()
        while not (self.r.read(self.t + "Wr_Idle") and self.r.read(self.t + "Rd_Idle")):
            if time.time() - t0 > self.timeout:
                raise TimeoutError(f"{self.t} Wr/Rd not idle after {self.timeout} s")
        self.r.write(self.t + "WrRd_Reset", 0)


class MemMux:
    """app.MemMuxInterface."""

    def __init__(self, regs):
        self.r = regs
        self.WrToDDR, self.RdFromDDR = MEMTYPE_DDR, MEMTYPE_DDR
        self.WrDataSrc, self.RdDataSrc = WR_SRC_ADC_TO_MEM, RD_SRC_MEM_TO_DAC
        self.WrTriggerEn, self.WrTriggerRdAddr = True, 0

    def run(self):
        assert 0 <= self.WrDataSrc <= 2 and 0 <= self.RdDataSrc <= 1 and self.WrTriggerRdAddr >= 0
        self.r.write("App_WriteToDDR", int(bool(self.WrToDDR)))
        self.r.write("App_ReadFromDDR", int(bool(self.RdFromDDR)))
        self.r.write("App_WrDataSrc", self.WrDataSrc)
        self.r.write("App_RdDataSrc", self.RdDataSrc)
        self.r.write("App_WrTriggerEn", int(bool(self.WrTriggerEn)))
        self.r.write("App_WrTriggerRdAddr", self.WrTriggerRdAddr)


class Mem:
    """ddr_interface.DDRCtrlInterface / ramplay_interface.RamplayCtrlInterface."""

    def __init__(self, regs, mem_type, mem_depth, wr_frame, rd_frame, sample_per_clk):
        self.MemType, self.MemDepth, self.SamplePerClk = mem_type, mem_depth, sample_per_clk
        self.Wr = MemCtrl(regs, mem_type, "Wr", wr_frame, mem_depth)
        self.Rd = MemCtrl(regs, mem_type, "Rd", rd_frame, mem_depth)
        self.WrRd = MemCommon(regs, mem_type, self.Wr, self.Rd)


# --------------------------------------------------------------------------------------------------- capture
class Capture:
    """The capture functions of the DataLogging design (hw_interface_init(PLAT, 512, 512) numbers)."""

    def __init__(self, fpga, params=PARAMS, log=None):
        self.fpga, self.P, self.log = fpga, params, log
        self.regs = Regs(fpga, log=log)
        sw = params["SWInt"]
        self.DDR = Mem(self.regs, "DDR", int(sw["DDR"]["MemDepth"]), sw["DDR"]["WrFrameLength"], sw["DDR"]["RdFrameLength"],
                       params["DDR"]["OutSamplePerClk"])
        self.Ram = Mem(self.regs, "Ram", int(sw["Ram"]["MemDepth"]), sw["Ram"]["WrFrameLength"], sw["Ram"]["RdFrameLength"],
                       params["RAMPlay"]["AppSamplePerClk"])
        self.MemMux = MemMux(self.regs)
        self.dma_wr_frame = sw["DMA"]["WrFrameLength"]
        self.dma_rd_frame = sw["DMA"]["RdFrameLength"]
        self.n_dac = params["DAC"]["ChannelNum"]
        self.n_adc = params["ADC"]["ChannelNum"]

    def _say(self, msg):
        if self.log:
            self.log(msg)

    def write_sig(self, mem, x, start_addr=0):
        """host_mem.write_txsig_to_mem / write_txframe_to_mem: (N x nch) int16 complex -> mem over MM2S."""
        words = pack_words(x)
        assert words.size % self.dma_wr_frame == 0, "waveform must fill whole DMA write frames"
        mem.Wr.stop()
        self.MemMux.WrToDDR = MEMTYPE_DDR if mem.MemType == "DDR" else MEMTYPE_RAM
        self.MemMux.WrDataSrc = WR_SRC_MM2S_TO_MEM
        self.MemMux.WrTriggerEn = False
        self.MemMux.run()
        dma_wr_len = words.size * self.P["MM2S"]["OutSamplePerClk"]
        mem_frame_size = mem.Wr.FrameLength * mem.SamplePerClk
        mem_wr_len = floor_align(dma_wr_len, mem_frame_size)
        mem.Wr.StartAddress = start_addr
        mem.Wr.BuffSize = mem_wr_len // mem.SamplePerClk
        mem.Wr.FrameIteration = mem_wr_len // mem_frame_size
        mem.Wr.FrameDelay, mem.Wr.FIFOBypass = 0, False
        mem.Wr.validate()
        end = mem.Wr.StartAddress + mem.Wr.BuffSize - 1
        assert end <= mem.MemDepth, f"write to {mem.MemType} would end at {end} > depth {mem.MemDepth}"
        mem.Wr.run()
        t0 = time.time()
        buf = self.fpga.write_stream(words, self.dma_wr_frame)
        mem.Wr.wait_complete()
        del buf
        self._say(f" wrote {words.size} words to {mem.MemType} in {time.time() - t0:.2f} s")
        return end

    def read_sig(self, mem, start_addr, samples_per_ch, nch):
        """host_mem.read_rxsig_from_mem / read_rxraw_from_mem: mem -> (samples x nch) over S2MM."""
        mem_rd_len_in = samples_per_ch * nch * 2
        mem.Rd.stop()
        self.MemMux.RdFromDDR = MEMTYPE_DDR if mem.MemType == "DDR" else MEMTYPE_RAM
        self.MemMux.RdDataSrc = RD_SRC_MEM_TO_S2MM
        self.MemMux.WrTriggerEn = False
        self.MemMux.run()
        mem_frame_size = mem.Rd.FrameLength * mem.SamplePerClk
        mem_rd_len = ceil_align(mem_rd_len_in, mem_frame_size)
        mem.Rd.StartAddress = start_addr
        mem.Rd.BuffSize = mem_rd_len // mem.SamplePerClk
        mem.Rd.FrameIteration = mem_rd_len // mem_frame_size
        mem.Rd.FrameDelay, mem.Rd.FIFOBypass = 0, False
        mem.Rd.validate()
        end = mem.Rd.StartAddress + mem.Rd.BuffSize - 1
        assert end <= mem.MemDepth, f"read of {mem.MemType} would end at {end} > depth {mem.MemDepth}"
        mem.Rd.run()
        t0 = time.time()
        rd_frame_samplenum = self.dma_rd_frame * self.P["S2MM"]["OutSamplePerClk"]
        dma_rd_len = floor_align(mem_rd_len, rd_frame_samplenum)
        n_words = dma_rd_len // self.P["S2MM"]["OutSamplePerClk"]
        words = self.fpga.read_stream(n_words, self.dma_rd_frame)
        mem.Rd.wait_complete()
        self._say(f" read {n_words} words from {mem.MemType} in {time.time() - t0:.2f} s")
        x = unpack_words(words, nch)
        return x[:samples_per_ch]

    def repeat_transmit_record(self, record_memdelay, ram_start, tx_len, ddr_start, rx_len):
        """sig_record.repeat_transmit_record with Tx = Ram (loops forever), Rx = DDR (one record)."""
        tx_mem, rx_mem = self.Ram, self.DDR
        tx_mem.Rd.stop()
        rx_mem.Wr.stop()
        self.MemMux.RdFromDDR = MEMTYPE_RAM
        self.MemMux.WrToDDR = MEMTYPE_DDR
        self.MemMux.WrDataSrc = WR_SRC_ADC_TO_MEM
        self.MemMux.RdDataSrc = RD_SRC_MEM_TO_DAC
        self.MemMux.WrTriggerEn = True
        self.MemMux.WrTriggerRdAddr = ram_start + record_memdelay
        self.MemMux.run()
        # record first: it waits for the trigger from the TX read address
        frame = rx_mem.Wr.FrameLength * rx_mem.SamplePerClk
        wr_len = ceil_align(rx_len * self.n_adc * 2, frame)
        rx_mem.Wr.StartAddress, rx_mem.Wr.BuffSize = ddr_start, wr_len // rx_mem.SamplePerClk
        rx_mem.Wr.FrameIteration, rx_mem.Wr.FrameDelay, rx_mem.Wr.FIFOBypass = wr_len // frame, 0, False
        rx_mem.Wr.validate()
        assert rx_mem.Wr.StartAddress + rx_mem.Wr.BuffSize - 1 <= rx_mem.MemDepth
        rx_mem.Wr.run()
        frame = tx_mem.Rd.FrameLength * tx_mem.SamplePerClk
        rd_len = ceil_align(tx_len * self.n_dac * 2, frame)
        tx_mem.Rd.StartAddress, tx_mem.Rd.BuffSize = ram_start, rd_len // tx_mem.SamplePerClk
        tx_mem.Rd.FrameIteration, tx_mem.Rd.FrameDelay, tx_mem.Rd.FIFOBypass = 0, 0, False
        tx_mem.Rd.validate()
        assert tx_mem.Rd.StartAddress + tx_mem.Rd.BuffSize - 1 <= tx_mem.MemDepth
        tx_mem.Rd.run()
        rx_mem.Wr.wait_complete()
        self._say(" recording to DDR completed")

    def stop_all(self):
        self.DDR.WrRd.stop()
        self.Ram.WrRd.stop()


def quantize(x, bits=16, amp_scale=0.95):
    """signal_gen.quantize: normalize by the largest |x| of the whole matrix, scale, round to integers
    (fi(.,1,bits,0) default: round to nearest, ties toward +inf; no saturation needed as |y| <= full)."""
    full = 2 ** (bits - 1) - 1
    y = x / np.max(np.abs(x)) * (full * amp_scale)
    return np.floor(y.real + 0.5) + 1j * np.floor(y.imag + 0.5)
