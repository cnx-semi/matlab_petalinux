#!/usr/bin/env python3
"""DAC -> ADC loopback latency with the DataLogging capture design, from Python (no MATLAB): the same experiment as
loopback_latency_run.m, the same waveform, estimator and CSV (tool = python).

  python loopback_latency_run.py --ip 192.168.1.100 --label py_pc03 --syncs 3 --captures 2 --rfdc-setup runs\\rftool_X.jsonl
  python loopback_latency_run.py --ip 192.168.1.100 --label py_pc03 --mts-only
  python loopback_latency_run.py --ip 192.168.1.100 --label py_pc03 --no-sync          (captures only)
  python loopback_latency_run.py --dryrun [--dryrun-inverted]                          (FakeFpga, no board)

One sync, by the option given:
  --rfdc-setup LOG  replay every command MATLAB's setup_rfdc sent to rftool (recorded with rftool_proxy.py):
                    the whole RFDC setup + MTS, as MATLAB does it (with the mixer frequency MATLAB used)
  --mts-only        only MultiConverter_Sync 1 -1 15 (DAC) then 0 -1 15 (ADC), on the converters as they are
  --no-sync         nothing: captures on the alignment the board has now
After each sync the mixer and Nyquist zone of the first DAC and ADC channel used are read back (GetMixerSettings,
GetNyquistZone: no change). Captures: TX waveform -> RAM (read back, compared), repeat_transmit_record, DDR -> host,
estimate of rx and of conj(rx) (spectrum normal or inverted), pairing compared with the XM650 loopback card.
"""
import argparse
import csv
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import loopback_latency as ll  # noqa: E402
import zcu216_capture as zc  # noqa: E402
import zcu216_link as zl  # noqa: E402

CSV_FIELDS = ["time", "tool", "mode", "label", "ip", "boot_id", "sync", "capture", "mts_dac_latency", "mts_adc_latency",
              "dac_pos", "adc_pos", "delay", "delay_int", "delay_frac", "gain_db", "phase_deg", "snr_db", "fit_rms_rad",
              "adc_peak_fs", "L", "periods", "mixer_ghz", "spectrum"]


def _nums(reply):
    out = []
    for t in reply.split():
        try:
            out.append(float(t))
        except ValueError:
            pass
    return out


def rfdc_state(r, P):
    """Read back (no change) the mixer frequency and Nyquist zone of the first DAC and ADC channel the design uses."""
    st = {}
    for name, typ, ch in (("DAC", 1, P["DAC"]["ChannelAssignment"][0]), ("ADC", 0, P["ADC"]["ChannelAssignment"][0])):
        tile, blk = divmod(ch, 4)
        try:
            m = _nums(r.cmd(f"GetMixerSettings {typ} {tile} {blk}"))
            z = _nums(r.cmd(f"GetNyquistZone {typ} {tile} {blk}"))
            st[name] = (m[3], int(z[3]), tile, blk)
        except Exception as e:     # a reply in another form: report, do not stop the run
            print(f"    warning: {name} mixer / Nyquist zone not read back: {e}")
    return st


def print_rfdc_state(st, P, mixer_ghz):
    for name, (f, zone, tile, blk) in st.items():
        fs = P["RFDC"][name]["Fs_MHz"]
        sig_zone = int(np.ceil(mixer_ghz * 1e3 / (fs / 2)))
        note = "" if (zone % 2) == (sig_zone % 2) else \
            f"   <- the signal ({mixer_ghz:g} GHz) is in zone {sig_zone}: other parity; the setting picks the mixer sign, see the spectrum check"
        print(f"    board {name} tile {(228 if name == 'DAC' else 224) + tile} ch {blk}: mixer {f:+.3f} MHz, "
              f"Nyquist zone setting {zone}{note}")


def do_sync(a, sync_no, P):
    """Returns (dac MTS reply, adc MTS reply, rfdc state); MTS replies are parsed dicts, or None."""
    if a.dryrun:
        return None, None, {}
    log = (lambda s: print(s)) if a.verbose else None
    mts = {}
    t0 = time.time()
    with zl.Rftool(a.ip, log=log) as r:
        if a.rfdc_setup:
            import rftool_proxy
            cmds, replies = rftool_proxy.commands_from_log(a.rfdc_setup)
            for c in cmds:
                if c.lower() == "disconnect":
                    continue
                rep = r.cmd(c)
                if c.startswith("MultiConverter_Sync"):
                    mts[c.split()[1]] = zl.parse_mts_reply(rep)
        elif a.mts_only:
            mts["1"] = r.mts_sync(1)
            mts["0"] = r.mts_sync(0)
        st = rfdc_state(r, P)
    d, ad = mts.get("1"), mts.get("0")
    if not a.no_sync:
        print(f"--- sync {sync_no} ({time.time() - t0:.1f} s): DAC status {d and d['status']} latency {d and d['latency']}, "
              f"ADC status {ad and ad['status']} latency {ad and ad['latency']}")
    return d, ad, st


def mixer_for_log(a, P):
    """Mixer frequency [GHz] for the log: --mixer-ghz, else the DAC SetMixerSettings of the replayed MATLAB setup,
    else model_init's value (platform_params.json)."""
    if a.mixer_ghz is not None:
        return a.mixer_ghz
    if a.rfdc_setup:
        import rftool_proxy
        for c in rftool_proxy.commands_from_log(a.rfdc_setup)[0]:
            t = c.split()
            if len(t) > 4 and t[0] == "SetMixerSettings" and t[1] == "1":
                return abs(float(t[4])) / 1e3
    return float(P["RFDC"]["DAC"]["IQMixerFreq_GHz"])


def board_info(a):
    if a.dryrun or a.no_ssh:
        return "dryrun" if a.dryrun else "", ""
    try:
        out = zl.Ssh(a.ip).run("cat /proc/sys/kernel/random/boot_id; tail -n 2 /mnt/mts_log.txt 2>/dev/null").splitlines()
        return out[0].strip(), "\n".join(out[1:])
    except Exception as e:
        print(f"warning: board log over SSH not read: {e}")
        return "", ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ip", default="192.168.1.100")
    ap.add_argument("--label", default="")
    ap.add_argument("--syncs", type=int, default=1)
    ap.add_argument("--captures", type=int, default=2)
    ap.add_argument("--L", type=int, default=4096)
    ap.add_argument("--periods", type=int, default=16)
    ap.add_argument("--scale", type=float, default=0.7)
    ap.add_argument("--record-memdelay", type=int, default=0)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--rfdc-setup", metavar="LOG")
    g.add_argument("--mts-only", action="store_true")
    g.add_argument("--no-sync", action="store_true")
    ap.add_argument("--mixer-ghz", type=float, default=None,
                    help="mixer frequency the board runs at, for the log (default: from --rfdc-setup LOG, else 3.35)")
    ap.add_argument("--dryrun", action="store_true")
    ap.add_argument("--dryrun-inverted", action="store_true", help="dry run with an inverted spectrum on the way")
    ap.add_argument("--no-ssh", action="store_true")
    ap.add_argument("--describe", action="store_true", help="print the board's IIO devices and exit")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--outdir", default=os.path.join(HERE, "runs"))
    a = ap.parse_args()
    a.dryrun = a.dryrun or a.dryrun_inverted
    if not (a.rfdc_setup or a.mts_only or a.no_sync or a.dryrun or a.describe):
        ap.error("choose how to sync: --rfdc-setup LOG, --mts-only or --no-sync")
    assert a.L % 2048 == 0
    os.makedirs(a.outdir, exist_ok=True)
    P = zc.PARAMS
    nd, na = P["DAC"]["ChannelNum"], P["ADC"]["ChannelNum"]
    dac_idx, adc_idx = P["DAC"]["ChannelAssignment"], P["ADC"]["ChannelAssignment"]
    xm650 = [adc_idx.index(ll.xm650_adc_for_dac(i)) if ll.xm650_adc_for_dac(i) in adc_idx else None for i in dac_idx]

    if a.dryrun:
        import test_offline
        fpga = test_offline.FakeFpga(P, 125.3 + 0.07 * np.arange(nd), 0.3 * np.exp(2j * np.pi * np.arange(1, nd + 1) / 8),
                                     xm650, inverted=a.dryrun_inverted)
    else:
        fpga = zl.FpgaIIO(a.ip)
        if a.describe:
            print(fpga.describe())
            return 0
    cap = zc.Capture(fpga, log=(print if a.verbose else None))
    mode = "dryrun" if a.dryrun else ("rfdc-setup" if a.rfdc_setup else "mts-only" if a.mts_only else "no-sync")
    mixer = mixer_for_log(a, P)
    print(f"=== loopback latency (python, {mode}): board {a.ip}, {a.syncs} sync(s) x {a.captures} capture(s), "
          f"L={a.L}, {a.periods} periods, mixer {mixer:g} GHz (XM650 passes 4.4-5.0 GHz)")
    tx = zc.quantize(ll.make_waveform(a.L, nd), 16, a.scale)
    rx_len = -(-a.L * a.periods // 2048) * 2048
    csv_path = os.path.join(a.outdir, "latency_log.csv")
    new = not os.path.exists(csv_path)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    saved = {"tx": tx}
    with open(csv_path, "a", newline="") as fcsv:
        w = csv.DictWriter(fcsv, CSV_FIELDS)
        if new:
            w.writeheader()
        for s in range(1, a.syncs + 1):
            mts_d, mts_a, st = do_sync(a, s, P)
            print_rfdc_state(st, P, mixer)
            boot_id, mts_tail = board_info(a)
            if mts_tail:
                print("    mts_log.txt: " + mts_tail.replace("\n", "\n                 "))
            cap.write_sig(cap.Ram, tx, 0)
            rb = cap.read_sig(cap.Ram, 0, a.L, nd)
            if not np.array_equal(rb, tx):
                raise RuntimeError(f"TX readback from RAM differs from the waveform written ({int(np.sum(rb != tx))} samples)")
            for c in range(1, a.captures + 1):
                t0 = time.time()
                cap.repeat_transmit_record(a.record_memdelay, 0, a.L, 0, rx_len)
                rx = cap.read_sig(cap.DDR, 0, rx_len, na)
                t = time.time() - t0
                est, spec, med = ll.estimate_either(rx, tx)
                best, lead = ll.best_pairs(est)
                peak = np.max(np.abs(np.concatenate([rx.real.ravel(), rx.imag.ravel()]))) / 32768
                print(f"    capture {s}.{c} ({t:.1f} s), ADC peak {peak:.2f} FS{' <- near clipping' if peak > 0.9 else ''}, "
                      f"spectrum {spec} (median best gain: normal {med['normal']:.1f} dB, inverted {med['inverted']:.1f} dB)")
                print("      DAC pos -> ADC pos   delay [samples]   gain [dB]   lead [dB]   phase [deg]   SNR [dB]   XM650")
                for d in range(nd):
                    r = best[d]
                    weak = est["snr_db"][r, d] < 20 or lead[d] < 10
                    card = "ok" if xm650[d] == r else ("-" if xm650[d] is None else f"expected {xm650[d] + 1}")
                    print(f"      {d + 1:7d} -> {r + 1:<7d}   {est['delay'][r, d]:14.4f}   {est['gain_db'][r, d]:9.2f}   "
                          f"{lead[d]:9.1f}   {est['phase_deg'][r, d]:11.2f}   {est['snr_db'][r, d]:8.1f}   {card}"
                          f"{'   (no loopback?)' if weak else ''}")
                    tau = est["delay"][r, d]
                    w.writerow({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": "python", "mode": mode,
                                "label": a.label, "ip": a.ip, "boot_id": boot_id, "sync": s, "capture": c,
                                "mts_dac_latency": mts_d["latency"][0] if mts_d else 0,
                                "mts_adc_latency": mts_a["latency"][0] if mts_a else 0,
                                "dac_pos": d + 1, "adc_pos": r + 1, "delay": f"{tau:.5f}", "delay_int": round(tau),
                                "delay_frac": f"{tau - round(tau):.5f}", "gain_db": f"{est['gain_db'][r, d]:.3f}",
                                "phase_deg": f"{est['phase_deg'][r, d]:.3f}", "snr_db": f"{est['snr_db'][r, d]:.1f}",
                                "fit_rms_rad": f"{est['fit_rms_rad'][r, d]:.4f}", "adc_peak_fs": f"{peak:.3f}",
                                "L": a.L, "periods": est["periods"], "mixer_ghz": f"{mixer:.4f}", "spectrum": spec})
                fcsv.flush()
                saved[f"rx_s{s}_c{c}"] = rx.astype(np.complex64)
                saved[f"delay_s{s}_c{c}"] = est["delay"]
                saved[f"gain_db_s{s}_c{c}"] = est["gain_db"]
            if mts_d:
                saved[f"mts_s{s}"] = np.array([mts_d["status"], mts_d["target"]] + mts_d["latency"] + mts_d["offset"]
                                              + [mts_a["status"], mts_a["target"]] + mts_a["latency"] + mts_a["offset"])
    if not a.dryrun:
        cap.stop_all()
    out = os.path.join(a.outdir, f"{(a.label or 'py').replace(' ', '_')}_{stamp}.npz")
    np.savez_compressed(out, **saved)
    print(f"=== saved {out} and {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
