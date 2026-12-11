#!/usr/bin/env python3
"""DAC -> ADC loopback latency: test waveform and delay estimator (numpy only).

Waveform: one period of L complex samples per DAC channel. Channel d carries a Zadoff-Chu sequence (root
ROOTS[d]) on the used frequency bins (|k| <= used_frac * L/2, DC excluded), so every channel has a flat
spectrum and the channels are nearly orthogonal (cross-correlation ~ 1/sqrt(Nzc)). The DAC plays it
periodically; the ADC records K >= 1 whole periods.

Estimator, per (RX channel, TX channel) pair: average the record over its whole periods, take the transfer
function H[k] = Y[k] X*[k] / |X[k]|^2 on the used bins, find the integer delay at the peak of the impulse
response, then the fraction from a weighted linear fit of the remaining phase across frequency. Returns the
delay in samples (mod L), the complex gain at the band centre (magnitude, phase) and an SNR estimate.

    python loopback_latency.py --selftest
"""
import argparse
import sys

import numpy as np

ROOTS = (1, 7, 11, 13, 17, 19, 23, 29)      # ZC roots, one per DAC channel (coprime with Nzc)


def largest_prime_le(n):
    for p in range(n, 1, -1):
        if all(p % q for q in range(2, int(p ** 0.5) + 1)):
            return p
    raise ValueError(n)


def used_bins(L, used_frac=0.75):
    """FFT bin indices used by the waveform: |k| <= used_frac*L/2, DC excluded, Nzc of them (prime)."""
    kmax = int(used_frac * L / 2)
    nzc = largest_prime_le(2 * kmax)
    pos = np.arange(1, nzc // 2 + 1)
    neg = -np.arange(1, nzc - pos.size + 1)
    k = np.sort(np.concatenate([neg, pos]))
    return k, nzc


def make_waveform(L=4096, n_ch=4, used_frac=0.75, peak=0.7):
    """(L, n_ch) complex periodic waveforms, peak |I|,|Q| = peak (full scale = 1)."""
    k, nzc = used_bins(L, used_frac)
    n = np.arange(nzc)
    X = np.zeros((L, n_ch), complex)
    for d in range(n_ch):
        u = ROOTS[d]
        zc = np.exp(-1j * np.pi * u * n * (n + 1) / nzc)
        X[k % L, d] = zc
    x = np.fft.ifft(X, axis=0)
    x *= peak / np.max(np.abs(np.concatenate([x.real, x.imag])))
    return x


def estimate(rx, tx, used_frac=0.75):
    """rx: (N, n_rx) record, N >= L; tx: (L, n_tx) one period. Returns dict of (n_rx, n_tx) arrays."""
    rx = np.atleast_2d(rx.T).T
    tx = np.atleast_2d(tx.T).T
    L = tx.shape[0]
    K = rx.shape[0] // L
    if K < 1:
        raise ValueError("record shorter than one period")
    seg = rx[: K * L].reshape(K, L, -1)
    Y = np.fft.fft(seg.mean(axis=0), axis=0)                    # (L, n_rx), coherent average
    # noise: spread of the periods around their mean (needs K >= 2)
    if K >= 2:
        Ys = np.fft.fft(seg - seg.mean(axis=0), axis=1)          # (K, L, n_rx), FFT over the samples
        noise_per_bin = (np.abs(Ys) ** 2).sum(axis=0) / (K - 1) / K   # (L, n_rx), variance of the mean
    else:
        noise_per_bin = None
    X = np.fft.fft(tx, axis=0)
    k, _ = used_bins(L, used_frac)
    kb = k % L
    n_rx, n_tx = Y.shape[1], X.shape[1]
    out = {name: np.zeros((n_rx, n_tx)) for name in ("delay", "gain_db", "phase_deg", "snr_db", "fit_rms_rad")}
    for r in range(n_rx):
        for d in range(n_tx):
            H = Y[kb, r] * np.conj(X[kb, d]) / np.abs(X[kb, d]) ** 2
            h = np.zeros(L, complex)
            h[kb] = H
            imp = np.fft.ifft(h)
            n0 = int(np.argmax(np.abs(imp)))                        # integer delay (mod L)
            Hr = H * np.exp(2j * np.pi * k * n0 / L)                # remove it
            w = np.abs(Hr) ** 2
            ph = np.angle(Hr * np.conj(np.sum(w * Hr) / np.sum(w)))  # phase around the mean, no wrapping
            ph = np.unwrap(ph[np.argsort(k)])
            ks = np.sort(k).astype(float)
            A = np.stack([ks, np.ones_like(ks)], axis=1)
            sw = np.sqrt(w[np.argsort(k)])
            coef, *_ = np.linalg.lstsq(A * sw[:, None], ph * sw, rcond=None)
            frac = -coef[0] * L / (2 * np.pi)
            tau = (n0 + frac) % L
            g = np.mean(H * np.exp(2j * np.pi * k * tau / L))       # complex gain, delay removed
            resid = ph - A @ coef
            out["delay"][r, d] = tau
            out["gain_db"][r, d] = 20 * np.log10(np.abs(g) + 1e-300)
            out["phase_deg"][r, d] = np.degrees(np.angle(g))
            out["fit_rms_rad"][r, d] = np.sqrt(np.average(resid ** 2, weights=w))
            if noise_per_bin is not None:
                sig = np.sum(np.abs(Y[kb, r]) ** 2)
                out["snr_db"][r, d] = 10 * np.log10(sig / np.sum(noise_per_bin[kb, r]))
            else:
                out["snr_db"][r, d] = np.nan
    out["periods"] = K
    return out


def xm650_adc_for_dac(dac_idx):
    """ADC channel that the HW-RFMC-XM650 loopback card wires to a DAC channel (Xilinx schematic 038-05009-01 rev
    A03, sheets 5-6; RFDC indices: DAC 0..15 = tiles 228..231, ADC 0..15 = tiles 224..227, 4 channels a tile).
    DAC tile 228+t channel c -> ADC tile 227-t channel (c+2) mod 4. The card passes 4.4-5.0 GHz (N79 filters)."""
    t, c = divmod(int(dac_idx), 4)
    return (3 - t) * 4 + (c + 2) % 4


def best_pairs(est):
    """Per TX channel: the RX channel with the largest gain, and its lead over the second largest [dB]."""
    g = est["gain_db"]
    best = np.argmax(g, axis=0)
    s = np.sort(g, axis=0)
    lead = s[-1] - s[-2] if g.shape[0] > 1 else np.full(g.shape[1], np.inf)
    return best, lead


def estimate_either(rx, tx, used_frac=0.75):
    """estimate() of rx and of conj(rx). A spectrum inverted once on the way (an ADC or a DAC Nyquist zone of the
    wrong parity flips that mixer's sign) makes conj(rx) the loopback of tx; with the wrong choice every pair's gain
    is about 10*log10(Nzc) ~ 35 dB lower. Returns (est, 'normal' | 'inverted', {spectrum: median best gain [dB]})."""
    e = {"normal": estimate(rx, tx, used_frac), "inverted": estimate(np.conj(rx), tx, used_frac)}
    med = {s: float(np.median(np.max(v["gain_db"], axis=0))) for s, v in e.items()}
    spec = "inverted" if med["inverted"] > med["normal"] + 10 else "normal"
    return e[spec], spec, med


def fractional_delay(x, tau):
    """Circular delay of the periodic signal x (L, ...) by tau samples (exact for a periodic band-limited x)."""
    L = x.shape[0]
    f = np.fft.fftfreq(L) * L
    return np.fft.ifft(np.fft.fft(x, axis=0) * np.exp(-2j * np.pi * f * tau / L)[:, None], axis=0)


def selftest():
    rng = np.random.default_rng(1)
    L, n_ch, K = 4096, 4, 8
    tx = make_waveform(L, n_ch)
    ok = True
    print(f"waveform: L={L}, {n_ch} channels, PAPR {10*np.log10(np.max(np.abs(tx)**2)/np.mean(np.abs(tx)**2)):.1f} dB")
    xc = np.abs(np.fft.ifft(np.fft.fft(tx[:, 0]) * np.conj(np.fft.fft(tx[:, 1])))).max() / np.sum(np.abs(tx[:, 0]) ** 2)
    print(f"cross-correlation ch0/ch1 peak: {20*np.log10(xc):.1f} dB")
    # loopback DAC d -> ADC perm[d], each with its own delay, gain and phase; small leakage between channels
    perm = [2, 0, 3, 1]
    taus = np.array([125.37, 125.37 + 0.25, 126.012, 3000.9])
    gains = np.array([0.5, 0.3, 0.8, 0.05]) * np.exp(1j * np.radians([10, -50, 170, 95]))
    for snr_db in (40, 20):
        rx = np.zeros((L, n_ch), complex)
        for d in range(n_ch):
            rx[:, perm[d]] += gains[d] * fractional_delay(tx[:, [d]], taus[d])[:, 0]
            rx[:, (perm[d] + 1) % n_ch] += 1e-3 * fractional_delay(tx[:, [d]], 7.0)[:, 0]   # -60 dB leak
        rx = np.tile(rx, (K, 1))
        p = np.mean(np.abs(rx) ** 2, axis=0)
        rx += (rng.standard_normal(rx.shape) + 1j * rng.standard_normal(rx.shape)) * np.sqrt(p / 2 / 10 ** (snr_db / 10))
        est = estimate(rx, tx)
        print(f"-- per-sample SNR {snr_db} dB, {K} periods")
        for d in range(n_ch):
            r = perm[d]
            e = est["delay"][r, d] - taus[d]
            ge = est["gain_db"][r, d] - 20 * np.log10(abs(gains[d]))
            pe = (est["phase_deg"][r, d] - np.degrees(np.angle(gains[d])) + 180) % 360 - 180
            best = int(np.argmax(est["gain_db"][:, d]))
            good = abs(e) < (2e-3 if snr_db >= 40 else 2e-2) and abs(ge) < 0.1 and abs(pe) < 1 and best == r
            ok &= good
            print(f"   DAC{d}->ADC{r}: delay {est['delay'][r, d]:10.4f} (err {e:+.5f}), gain err {ge:+.3f} dB, "
                  f"phase err {pe:+.2f} deg, SNR {est['snr_db'][r, d]:.1f} dB, found ADC{best} {'ok' if good else 'FAIL'}")
    print("SELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    sys.exit(selftest() if a.selftest else 0)
