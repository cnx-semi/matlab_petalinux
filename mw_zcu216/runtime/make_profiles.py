#!/usr/bin/env python3
"""Profile folders of the runtime server.

    python make_profiles.py cut LOG.txt profiles/NAME          recording of record_converters.py -> clock.cfg, converters.cfg, after_align.cfg
    python make_profiles.py card --bit FILE --build N OUT      settings for the SD card (copied to /mnt/radar): both profiles for this
                                                               image, and stage.json "none". N: the value of IPCore_Timestamp of the build"""
import argparse
import hashlib
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
TEXT = {"245.76": "Radar, IF 3.35 GHz, 491.52 MS/s", "245.76-zone2": "TEST with the RF board: radar, IF 3.35 GHz, DAC in mix mode",
        "loopback": "Loopback card XM650, 4.65 GHz, 491.52 MS/s"}


def second_zone(lines, adc_too=True):
    """MATLAB R2021a never sends the zone when the mixers are on (LOOPBACK_TEST.md). For the loopback both converters are set to an even
    zone, after the tiles have started and before the mixers. The DAC then works in mix mode; its inverse sinc filter (value 1 is the
    one of zone 1) is off. The one of zone 2 (value 2) is flat only in 80% of the zone, and the signal goes to its upper end."""
    i = next(k for k, x in enumerate(lines) if x.startswith("SetMixerSettings"))
    zone = ["SetNyquistZone %d %d %d 2" % (kind, t, b) for kind in ((1, 0) if adc_too else (1,)) for t in range(4) for b in range(4)]
    return [" ".join(x.split()[:3] + ["0"]) if x.startswith("SetInvSincFIR") else x for x in lines[:i] + zone + lines[i:]]


def cut(log, out, even=False, dac_only=False):
    with open(log) as f:
        lines = [x.split("\t")[0].strip() for x in f]
    lines = [x for x in lines if x and x.split()[0] not in ("RF_ReadReg32", "TermMode", "getlog", "disconnect") and not x.startswith("Get")]
    first = next(i for i, x in enumerate(lines) if x.startswith("MultiConverter_Sync"))
    last = max(i for i, x in enumerate(lines) if x.startswith("MultiConverter_Sync"))
    before = lines[:first]
    clock = [x for x in before if x.startswith("SetExt")]
    parts = {"clock.cfg": ("The clock card: only sent when it is not locked at the wanted frequency", clock),
             "converters.cfg": ("Converters up to the alignment", (lambda x: second_zone(x, not dac_only) if even else x)([x for x in before if x not in clock])),
             "after_align.cfg": ("After the alignment: the oscillators of all mixers start again with SYSREF", lines[last + 1:])}
    os.makedirs(out, exist_ok=True)
    for name, (text, x) in parts.items():
        with open(os.path.join(out, name), "w", newline="\n") as f:
            f.write("# %s%s. As MATLAB R2021a sends it (hw_interface.setup_rfdc), recorded by record_converters.py\n" % (text, "; the zone commands and inverse sinc 0 are ADDED here" if even and name == "converters.cfg" else "") + "\n".join(x) + "\n")
        print("%s: %d commands" % (name, len(x)))


def card(bit, build, out):
    with open(bit, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    for name, text in TEXT.items():
        d = os.path.join(out, "profiles", name)
        os.makedirs(d, exist_ok=True)
        for x in ("clock.cfg", "converters.cfg", "after_align.cfg"):
            shutil.copy(os.path.join(HERE, "profiles", name, x), d)
        with open(os.path.join(d, "profile.json"), "w", newline="\n") as f:
            json.dump(dict(text=text, bitstream="window_if", bit=os.path.basename(bit), sha256=sha, build=build, header_version=4, sample_clock_hz=491520000, refclk_mhz=245.76,
                           design=dict(samples_per_clock=2, doppler_fft=128, range_bins=64, symbol_samples=768), loopback=name == "loopback",
                           clock="clock.cfg", converters="converters.cfg", after_align="after_align.cfg", mts={},
                           **(dict(expect=dict(dac_zone=2, adc_zone=2 if name == "loopback" else 1, dac_inverse_sinc=0, **(dict(adc_calibration=2) if name == "loopback" else {}))) if name != "245.76" else {}),
                           **(dict(disabled="Switched off until the first test with the RF board. It needs a lower TX gain first, its own calibration and its own delay.") if name == "245.76-zone2" else {})), f, indent=1)
    with open(os.path.join(out, "stage.json"), "w", newline="\n") as f:
        json.dump({"stage": "none"}, f)
    print("written: %s. No stage; no fixed MTS target yet." % out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Profile folders of the runtime server")
    s = p.add_subparsers(dest="do", required=True)
    q = s.add_parser("cut")
    q.add_argument("log")
    q.add_argument("out")
    q.add_argument("--even-zone", action="store_true", help="add the commands for an even Nyquist zone (loopback, 4.65 GHz)")
    q.add_argument("--dac-only", action="store_true", help="with --even-zone: leave the ADC in its odd zone (3.35 GHz is in zone 3 of the ADC)")
    q = s.add_parser("card")
    q.add_argument("--bit", required=True)
    q.add_argument("--build", type=int, required=True)
    q.add_argument("out")
    a = p.parse_args()
    cut(a.log, a.out, a.even_zone, a.dac_only) if a.do == "cut" else card(a.bit, a.build, a.out)
