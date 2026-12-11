#!/usr/bin/env python3
"""Offline tests of the Python port (no board):  python test_offline.py
 1 DMA packing against MATLAB's own functions (testvec/ from loopback_latency_run('Mode','dryrun'))
 2 waveform + quantize against MATLAB's tx (bit exact)
 3 estimator against MATLAB's estimate of the same capture
 4 Capture (register sequence, address math, DMA) end to end on FakeFpga: a behavioural model of the DataLogging
   design (registers, RAM, DDR, loopback DAC -> ADC with known delays)
 5 Rftool client against a fake rftool (accept order data -> command, '\\r\\n' replies, MTS reply parsing)
 6 rftool_proxy between a client and the fake rftool: log, then commands_from_log
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import loopback_latency as ll  # noqa: E402
import rftool_proxy  # noqa: E402
import zcu216_capture as zc  # noqa: E402
import zcu216_link as zl  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'} {name}{(': ' + detail) if detail else ''}")
    if not ok:
        FAILS.append(name)


def rd(name, dtype):
    return np.fromfile(os.path.join(HERE, "testvec", name), dtype=dtype)


def iq_to_complex(v, n_rows, n_ch):
    v = v.astype(np.float64).reshape(n_ch, n_rows, 2)          # channel after channel, I/Q interleaved
    return (v[..., 0] + 1j * v[..., 1]).T


# ---------------------------------------------------------------------------------------------------------- 1-3
def test_vectors():
    E = json.load(open(os.path.join(HERE, "testvec", "expected.json")))
    L, nd = E["tx_shape"]
    N, na = E["rx_shape"]
    tx = iq_to_complex(rd("tx_iq_int16.bin", "<i2"), L, nd)
    rx = iq_to_complex(rd("rx_iq_int16.bin", "<i2"), N, na)
    txw, rxw = rd("tx_words_u64.bin", "<u8"), rd("rx_words_u64.bin", "<u8")
    check("pack_words(tx) == MATLAB assemble_txframe_sig words", np.array_equal(zc.pack_words(tx), txw), f"{txw.size} words")
    check("pack_words(rx) == MATLAB words (S2MM layout)", np.array_equal(zc.pack_words(rx), rxw), f"{rxw.size} words")
    check("unpack_words(MATLAB rx words) == MATLAB rx waveform", np.array_equal(zc.unpack_words(rxw, na), rx))
    py_tx = zc.quantize(ll.make_waveform(L, nd), 16, 0.7)
    nbad = int(np.sum(py_tx != tx))
    check("Python waveform + quantize == MATLAB tx (bit exact)", nbad == 0, f"{nbad} of {tx.size} samples differ")
    est = ll.estimate(rx, tx)
    for k in ("delay", "gain_db", "phase_deg", "snr_db"):
        m = np.array(E[k])
        dm = est[k] - m
        if k == "phase_deg":
            dm = (dm + 180) % 360 - 180
        best = np.argmax(m, axis=0) if k == "gain_db" else None
        err = np.max(np.abs(dm[np.argmax(np.array(E["gain_db"]), axis=0), np.arange(nd)]))
        check(f"estimate {k} == MATLAB (loopback pairs)", err < 1e-9, f"max diff {err:.2e}")
        del best


# ------------------------------------------------------------------------------------------------------------ 4
class FakeFpga:
    """Behavioural model of the DataLogging design for Capture: register file, RAM, DDR, DMA, DAC -> ADC loopback."""

    def __init__(self, params, taus, gains, perm, noise=2.0, inverted=False):
        self.P = params
        self.inverted = inverted   # spectrum inverted on the way (a Nyquist zone of the wrong parity)
        self.regs = {}
        self.off = {n: r["offset"] for n, r in zc.REGMAP["registers"].items()}
        self.name = {v: k for k, v in self.off.items()}
        self.ram = np.zeros(params["RAMPlay"]["RAMDepth"] * params["RAMPlay"]["AppSamplePerClk"], np.int16)
        self.ddr = {}
        self.taus, self.gains, self.perm, self.noise = taus, gains, perm, noise
        self.armed_wr = None       # (mem, start) for an MM2S write
        self.armed_rd = None       # (mem, start, n) for an S2MM read
        self.armed_rec = None      # (start, n values) for an ADC record
        self.log = []

    def g(self, n):
        return self.regs.get(self.off[n], 0)

    def write_reg(self, off, val):
        self.regs[off] = val
        n = self.name[off]
        self.log.append((n, val))
        if val != 1 or not n.endswith("_Trigger"):
            return
        mem = n[:3] if n.startswith("Ram") else "DDR"
        spc = self.P["RAMPlay"]["AppSamplePerClk"] if mem == "Ram" else self.P["DDR"]["OutSamplePerClk"]
        if n in ("RamWr_Trigger", "DDRWr_Trigger"):
            start, size = self.g(mem + "Wr_StartAddress"), self.g(mem + "Wr_BuffSize")
            to_ddr = bool(self.g("App_WriteToDDR"))
            assert to_ddr == (mem == "DDR"), "MemMux WriteToDDR does not match the memory triggered"
            if self.g("App_WrDataSrc") == zc.WR_SRC_MM2S_TO_MEM:
                self.armed_wr = (mem, start * spc, size * spc)
            elif self.g("App_WrDataSrc") == zc.WR_SRC_ADC_TO_MEM and self.g("App_WrTriggerEn"):
                self.armed_rec = (start * spc, size * spc)
        elif n in ("RamRd_Trigger", "DDRRd_Trigger"):
            start, size = self.g(mem + "Rd_StartAddress"), self.g(mem + "Rd_BuffSize")
            assert bool(self.g("App_ReadFromDDR")) == (mem == "DDR")
            if self.g("App_RdDataSrc") == zc.RD_SRC_MEM_TO_S2MM:
                self.armed_rd = (mem, start * spc, size * spc)
            elif self.g("App_RdDataSrc") == zc.RD_SRC_MEM_TO_DAC and self.armed_rec is not None:
                assert mem == "Ram" and self.g("RamRd_FrameIteration") == 0, "TX should loop from RAM"
                assert self.g("App_WrTriggerRdAddr") == start + 0, "record trigger at the TX start address"
                self._loopback(start * spc, size * spc)

    def read_reg(self, off):
        return 1 if self.name[off].endswith("_Idle") else self.regs.get(off, 0)

    def _mem_put(self, mem, start, seq):
        if mem == "Ram":
            self.ram[start:start + seq.size] = seq
        else:
            for i, v in enumerate(np.split(seq, max(1, seq.size // 32768))):
                self.ddr[start + i * 32768] = v

    def _mem_get(self, mem, start, n):
        if mem == "Ram":
            return self.ram[start:start + n].copy()
        return np.concatenate([self.ddr[start + i] for i in range(0, n, 32768)])[:n]

    def _loopback(self, start, n):
        nd, na = self.P["DAC"]["ChannelNum"], self.P["ADC"]["ChannelNum"]
        tx = self.ram[start:start + n].astype(float).reshape(-1, nd, 2)
        tx = tx[..., 0] + 1j * tx[..., 1]
        rec_start, rec_n = self.armed_rec
        N = rec_n // (na * 2)
        L = tx.shape[0]
        rx = np.zeros((L, na), complex)
        for d in range(nd):
            rx[:, self.perm[d]] += self.gains[d] * ll.fractional_delay(tx[:, [d]], self.taus[d])[:, 0]
        rx = np.tile(rx, (-(-N // L), 1))[:N]
        if self.inverted:
            rx = np.conj(rx)
        rx += self.noise * (np.random.default_rng(3).standard_normal(rx.shape) + 1j * np.random.default_rng(4).standard_normal(rx.shape))
        v = np.empty((N, na, 2), np.int16)
        v[..., 0], v[..., 1] = np.floor(rx.real + 0.5), np.floor(rx.imag + 0.5)
        self._mem_put("DDR", rec_start, v.reshape(-1))
        self.armed_rec = None

    def write_stream(self, words, frame_len):
        mem, start, n = self.armed_wr
        seq = np.ascontiguousarray(words).view("<i2").reshape(-1, 4)[:, ::-1].reshape(-1)
        assert seq.size == n, f"MM2S delivered {seq.size} values, {mem} write expects {n}"
        self._mem_put(mem, start, seq)
        self.armed_wr = None
        return object()

    def read_stream(self, n_words, frame_len, progress=None):
        mem, start, n = self.armed_rd
        assert n_words * 4 <= n
        seq = self._mem_get(mem, start, n_words * 4)
        self.armed_rd = None
        return np.ascontiguousarray(seq.reshape(-1, 4)[:, ::-1]).view("<u8").reshape(-1)


def test_capture():
    P = zc.PARAMS
    L, periods, nd = 4096, 16, P["DAC"]["ChannelNum"]
    perm = [3, 2, 1, 0, 7, 6, 5, 4]
    taus = 124.6 + 0.11 * np.arange(nd)
    gains = 0.25 * np.exp(1j * np.radians(40 * np.arange(nd)))
    fake = FakeFpga(P, taus, gains, perm)
    cap = zc.Capture(fake)
    tx = zc.quantize(ll.make_waveform(L, nd), 16, 0.7)
    cap.write_sig(cap.Ram, tx, 0)
    rb = cap.read_sig(cap.Ram, 0, L, nd)
    check("TX written to RAM over MM2S and read back over S2MM is identical", np.array_equal(rb, tx))
    rx_len = L * periods
    cap.repeat_transmit_record(0, 0, L, 0, rx_len)
    rx = cap.read_sig(cap.DDR, 0, rx_len, P["ADC"]["ChannelNum"])
    check("DDR record has the requested length", rx.shape == (rx_len, P["ADC"]["ChannelNum"]), str(rx.shape))
    est = ll.estimate(rx, tx)
    found = np.argmax(est["gain_db"], axis=0)
    err = max(abs(est["delay"][perm[d], d] - taus[d]) for d in range(nd))
    check("loopback pairing found from the data", list(found) == perm, f"{list(found)}")
    check("delays found within 0.01 sample", err < 0.01, f"max error {err:.4f}")
    names = [n for n, _ in fake.log]
    i_wr, i_trig = names.index("RamWr_Reset"), names.index("RamWr_Trigger")
    check("MemCtrl.Run order: Reset, config, Trigger 1 then 0",
          i_wr < names.index("RamWr_StartAddress") < i_trig and fake.log[i_trig + 1] == ("RamWr_Trigger", 0))
    i_rec, i_tx = names.index("DDRWr_Trigger"), len(names) - 1 - names[::-1].index("RamRd_Trigger")
    check("record armed before the TX starts (as repeat_transmit_record)", i_rec < i_tx)


def test_xm650_spectrum():
    """XM650 pairing (schematic 038-05009-01 A03) and a weak loopback (3.35 GHz through the 4.4-5.0 GHz filters),
    with the spectrum normal and inverted (one Nyquist zone of the wrong parity)."""
    P = zc.PARAMS
    L, periods, nd, na = 4096, 4, P["DAC"]["ChannelNum"], P["ADC"]["ChannelNum"]
    dac_idx, adc_idx = P["DAC"]["ChannelAssignment"], P["ADC"]["ChannelAssignment"]
    sheet = {0: 14, 1: 15, 2: 12, 3: 13, 4: 10, 5: 11, 6: 8, 7: 9,     # DAC228/229 -> ADC227/226 (sheet 5)
             8: 6, 9: 7, 10: 4, 11: 5, 12: 2, 13: 3, 14: 0, 15: 1}     # DAC230/231 -> ADC225/224 (sheet 6)
    check("xm650_adc_for_dac == schematic sheets 5-6 (16 channels)",
          all(ll.xm650_adc_for_dac(d) == sheet[d] for d in range(16)))
    perm = [adc_idx.index(ll.xm650_adc_for_dac(i)) for i in dac_idx]
    check("DataLogging DAC positions 1..8 -> ADC positions 7,8,5,6,3,4,1,2 on the XM650",
          [p + 1 for p in perm] == [7, 8, 5, 6, 3, 4, 1, 2], str([p + 1 for p in perm]))
    taus = 131.4 + 0.05 * np.arange(nd)
    gains = 0.02 * np.exp(1j * np.radians(25 * np.arange(nd)))       # about -34 dB
    tx = zc.quantize(ll.make_waveform(L, nd), 16, 0.7)
    for inv in (False, True):
        cap = zc.Capture(FakeFpga(P, taus, gains, perm, noise=4.0, inverted=inv))
        cap.write_sig(cap.Ram, tx, 0)
        cap.repeat_transmit_record(0, 0, L, 0, L * periods)
        rx = cap.read_sig(cap.DDR, 0, L * periods, na)
        est, spec, med = ll.estimate_either(rx, tx)
        best, lead = ll.best_pairs(est)
        want = "inverted" if inv else "normal"
        err = max(abs(est["delay"][perm[d], d] - taus[d]) for d in range(nd))
        check(f"spectrum {want} recognised", spec == want,
              f"median best gain: normal {med['normal']:.1f} dB, inverted {med['inverted']:.1f} dB")
        check(f"  ({want}) XM650 pairing found, lead over the next ADC >= 20 dB",
              list(best) == perm and min(lead) >= 20, f"min lead {min(lead):.1f} dB")
        check(f"  ({want}) delays within 0.01 sample at -34 dB", err < 0.01, f"max error {err:.4f}")


# ---------------------------------------------------------------------------------------------------------- 5-6
class FakeRftool:
    """Accepts data then command connections (as rftool); answers each '\\n' line with one '\\r\\n' line."""

    def __init__(self, port_cmd, port_data):
        self.cmd = socket.socket(); self.cmd.bind(("127.0.0.1", port_cmd)); self.cmd.listen(1)
        self.data = socket.socket(); self.data.bind(("127.0.0.1", port_data)); self.data.listen(1)
        self.order, self.got = [], []
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            d, _ = self.data.accept(); self.order.append("data")
            c, _ = self.cmd.accept(); self.order.append("cmd")
            buf = b""
            while True:
                try:
                    chunk = c.recv(4096)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip().decode()
                    self.got.append(line)
                    f = line.split()
                    if f[0] == "MultiConverter_Sync":
                        rep = f"MultiConverter_Sync 0 {f[2]} 1 2 3 4 160 160 160 160 0 "
                    elif f[0] == "disconnect":
                        rep = "disconnect"
                    elif f[0] == "Bad":
                        rep = "ERROR: command not defined"
                    else:
                        rep = f[0] + " 0|second line"
                    c.sendall(rep.encode() + b"\r\n")
                    if f[0] == "disconnect":
                        break
            c.close(); d.close()


def test_rftool():
    fake = FakeRftool(18081, 18082)
    r = zl.Rftool("127.0.0.1", cmd_port=18081, data_port=18082, timeout=5)
    rep = r.cmd("GetIPStatus")
    check("rftool: one reply line per command", rep == "GetIPStatus 0|second line", rep)
    m = r.mts_sync(1)
    check("rftool: MTS reply parsed", m["status"] == 0 and m["target"] == -1 and m["latency"] == [160] * 4
          and m["offset"] == [1, 2, 3, 4], str(m))
    try:
        r.cmd("Bad")
        check("rftool: ERROR reply raises", False)
    except zl.RftoolError:
        check("rftool: ERROR reply raises", True)
    r.close()
    time.sleep(0.3)
    check("rftool: data connection before command connection", fake.order[:2] == ["data", "cmd"], str(fake.order))
    check("rftool: close() sends disconnect", fake.got[-1] == "disconnect", str(fake.got))
    # proxy in front of the same fake server (ports 8081/8082 must be free on this PC)
    log = os.path.join(HERE, "runs", "test_proxy.jsonl")
    if os.path.exists(log):
        os.remove(log)
    env = dict(os.environ, RFTOOL_PROXY_QUIET="1")
    # the proxy forwards to the same port numbers on the board; for the test run a proxy instance pointed at the
    # fake, which listens on 8081/8082 of 127.0.0.2 (another loopback address)
    fake3 = FakeRftool_on("127.0.0.2")
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "rftool_proxy.py"), "127.0.0.2", log], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(1.5)
        r = zl.Rftool("127.0.0.1", timeout=5)
        r.cmd("SetMixerSettings 0 0 3350")
        r.mts_sync(0)
        r.close()
        time.sleep(0.5)
    finally:
        p.terminate()
        p.wait(5)
    cmds, replies = rftool_proxy.commands_from_log(log)
    check("proxy: commands recorded in order", cmds == ["SetMixerSettings 0 0 3350", "MultiConverter_Sync 0 -1 15", "disconnect"], str(cmds))
    check("proxy: replies recorded", len(replies) == 3 and replies[1].startswith("MultiConverter_Sync 0 -1"), str(replies))
    check("proxy: fake saw the same commands", fake3.got == cmds, str(fake3.got))


def FakeRftool_on(host):
    f = FakeRftool.__new__(FakeRftool)
    f.cmd = socket.socket(); f.cmd.bind((host, 8081)); f.cmd.listen(1)
    f.data = socket.socket(); f.data.bind((host, 8082)); f.data.listen(1)
    f.order, f.got = [], []
    threading.Thread(target=f.run, daemon=True).start()
    return f


if __name__ == "__main__":
    os.makedirs(os.path.join(HERE, "runs"), exist_ok=True)
    test_vectors()
    test_capture()
    test_xm650_spectrum()
    test_rftool()
    print(f"=== {'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    sys.exit(1 if FAILS else 0)
