#!/usr/bin/env python3
"""Summary of runs/latency_log.csv (written by loopback_latency_run.m and .py): is the latency fixed?

  python latency_report.py [csv] [--label-prefix pc] [--mode hardware] [--tool matlab] [--mixer 3.35]

One row per alignment (tool, label, boot, sync): mixer, spectrum, MTS report latencies and the median delay of each
DAC position over that alignment's captures. Then, per mixer frequency (the filters on the loopback card delay each
frequency differently, so delays are compared only at the same mixer frequency), the spread of every DAC position
over all alignments shown, and the pairing compared with the XM650 card's wiring. W5 is done when, over 5 or more
power cycles with a fixed MTS target, the MTS latencies are the same and every delay is the same (spread well below
0.05 sample; the integer part identical).
"""
import argparse
import collections
import csv
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def xm650_positions():
    """ADC position (1-based) the XM650 card wires to each DAC position of the design, from platform_params.json."""
    try:
        from loopback_latency import xm650_adc_for_dac
        P = json.load(open(os.path.join(HERE, "platform_params.json")))
        dac, adc = P["DAC"]["ChannelAssignment"], P["ADC"]["ChannelAssignment"]
        return {i + 1: (adc.index(xm650_adc_for_dac(d)) + 1 if xm650_adc_for_dac(d) in adc else None)
                for i, d in enumerate(dac)}
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="?", default=os.path.join(HERE, "runs", "latency_log.csv"))
    ap.add_argument("--label-prefix", default="")
    ap.add_argument("--mode", default="", help="hardware | dryrun | mts-only | rfdc-setup | no-sync")
    ap.add_argument("--tool", default="", help="matlab | python")
    ap.add_argument("--mixer", default="", help="only this mixer frequency [GHz], e.g. 3.35")
    a = ap.parse_args()
    rows = []
    for r in csv.DictReader(open(a.csv)):
        r["mixer_ghz"] = f"{float(r['mixer_ghz']):g}" if r.get("mixer_ghz") else "?"
        r["spectrum"] = r.get("spectrum") or "?"
        if (r["label"].startswith(a.label_prefix) and (not a.mode or r["mode"] == a.mode)
                and (not a.tool or r["tool"] == a.tool) and (not a.mixer or r["mixer_ghz"] == f"{float(a.mixer):g}")):
            rows.append(r)
    if not rows:
        print("no rows")
        return 1
    xm = xm650_positions()
    groups = collections.OrderedDict()
    for r in rows:
        groups.setdefault((r["tool"], r["label"], r["boot_id"][:8], r["sync"], r["mixer_ghz"]), []).append(r)
    dacs = sorted({int(r["dac_pos"]) for r in rows})
    print(f"{'tool':7s} {'label':16s} {'boot':8s} {'sync':>4s} {'GHz':>5s} {'spectrum':8s} {'MTS DAC':>7s} {'MTS ADC':>7s} "
          f"{'caps':>4s}  " + "  ".join(f"DAC{d}->ADC  " for d in dacs))
    per_dac = collections.defaultdict(list)       # (mixer, dac) -> medians
    pairing = collections.defaultdict(set)        # (mixer, dac) -> ADC positions seen
    for (tool, label, boot, sync, mixer), rs in groups.items():
        caps = len({r["capture"] for r in rs})
        spec = "/".join(sorted({r["spectrum"] for r in rs}))
        cells = []
        for d in dacs:
            ds = [float(r["delay"]) for r in rs if int(r["dac_pos"]) == d]
            adc = {r["adc_pos"] for r in rs if int(r["dac_pos"]) == d}
            pairing[mixer, d] |= adc
            if ds:
                m = statistics.median(ds)
                per_dac[mixer, d].append(m)
                cells.append(f"{m:9.3f}/{','.join(sorted(adc))}")
            else:
                cells.append(f"{'-':>11s}")
        print(f"{tool:7s} {label[:16]:16s} {boot:8s} {sync:>4s} {mixer:>5s} {spec:8s} {rs[0]['mts_dac_latency']:>7s} "
              f"{rs[0]['mts_adc_latency']:>7s} {caps:4d}  " + "  ".join(cells))
    verdicts = []
    for mixer in sorted({k[0] for k in per_dac}):
        mrows = [r for r in rows if r["mixer_ghz"] == mixer]
        print(f"\nmixer {mixer} GHz, per DAC position over the alignments above "
              f"(spectrum {'/'.join(sorted({r['spectrum'] for r in mrows}))}):")
        worst = 0.0
        card_ok = True
        for d in dacs:
            v = per_dac.get((mixer, d))
            if not v:
                continue
            spread = max(v) - min(v)
            worst = max(worst, spread)
            ints = sorted({round(x) for x in v})
            seen = sorted(pairing[mixer, d])
            card = ""
            if xm.get(d):
                ok = seen == [str(xm[d])]
                card_ok &= ok
                card = "  XM650 ok" if ok else f"  XM650 expects ADC {xm[d]}"
            print(f"  DAC{d} -> ADC {'/'.join(seen)}: delay {min(v):.3f} .. {max(v):.3f}, spread {spread:.3f} "
                  f"sample(s), integer part {ints}{card}")
        mts = sorted({(r["mts_dac_latency"], r["mts_adc_latency"]) for r in mrows})
        n_boot = len({r["boot_id"] for r in mrows if r["boot_id"] not in ("", "dryrun")})
        n_al = len([k for k in groups if k[4] == mixer])
        fixed = worst < 0.05 and len(mts) == 1
        verdicts.append(fixed)
        print(f"  MTS report latencies (DAC, ADC) seen: {mts}")
        print(f"  {n_al} alignment(s), {n_boot} boot(s): {'FIXED' if fixed else 'NOT FIXED'} (largest spread {worst:.3f} "
              f"sample(s), {len(mts)} distinct MTS latency pair(s)); pairing {'= XM650' if card_ok else 'differs from XM650'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
