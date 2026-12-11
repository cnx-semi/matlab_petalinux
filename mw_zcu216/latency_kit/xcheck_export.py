#!/usr/bin/env python3
"""Cross-check Python vs MATLAB: write a synthetic loopback capture and the Python estimate to binary files.
    python3 xcheck_export.py <out dir>
Files (little-endian float64): tx.bin (L x n_ch complex, column-major, re/im interleaved), rx.bin (N x n_ch),
py_est.bin (5 fields x n_ch x n_ch: delay, gain_db, phase_deg, snr_db, fit_rms_rad, column-major), dims.txt.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopback_latency as ll  # noqa: E402


def wr(path, a):
    a = np.asarray(a)
    if np.iscomplexobj(a):
        v = np.stack([a.real.T.ravel(), a.imag.T.ravel()], axis=1).ravel()   # column-major, re/im interleaved
    else:
        v = a.T.ravel()
    v.astype("<f8").tofile(path)


out = sys.argv[1]
os.makedirs(out, exist_ok=True)
rng = np.random.default_rng(7)
L, n_ch, K = 4096, 4, 6
tx = ll.make_waveform(L, n_ch)
perm = [1, 3, 0, 2]
taus = [125.25, 126.6, 124.01, 125.9]
gains = np.array([0.4, 0.6, 0.2, 0.9]) * np.exp(1j * np.radians([30, -120, 60, 0]))
rx = np.zeros((L, n_ch), complex)
for d in range(n_ch):
    rx[:, perm[d]] += gains[d] * ll.fractional_delay(tx[:, [d]], taus[d])[:, 0]
rx = np.tile(rx, (K, 1))
rx += (rng.standard_normal(rx.shape) + 1j * rng.standard_normal(rx.shape)) * 0.01
est = ll.estimate(rx, tx)
wr(os.path.join(out, "tx.bin"), tx)
wr(os.path.join(out, "rx.bin"), rx)
wr(os.path.join(out, "py_est.bin"),
   np.stack([est[f] for f in ("delay", "gain_db", "phase_deg", "snr_db", "fit_rms_rad")], axis=2).transpose(2, 0, 1)
   .reshape(5, -1).T)
open(os.path.join(out, "dims.txt"), "w").write(f"{L} {n_ch} {rx.shape[0]}\n")
for d in range(n_ch):
    r = perm[d]
    print(f"py DAC{d}->ADC{r}: delay {est['delay'][r, d]:.6f}  gain {est['gain_db'][r, d]:.4f} dB  "
          f"phase {est['phase_deg'][r, d]:.4f}  snr {est['snr_db'][r, d]:.2f} dB")
