#!/usr/bin/env python3
"""Checks of frame_header.py against headers made by the implementation's own encoder (testvec/, from
make_fh_vectors.m: header_words of test_readout_w6.m; v1, v2 and v3), plus length-driven skipping, Cal_Id values on
v2 bytes, v4 (draft layout on the encoder's v3 bytes, no encoder vectors yet), a later version, snapshots and bad input. Standard library only.
    python test_frame_header.py   (exit code = number of failed checks)"""
import json
import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import frame_header as fh  # noqa: E402

PASS = FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL " + name)


def expected(c):
    """The fields as the design notes define them, from the encoder's inputs."""
    f, g, p, hv = c["f"], c["g"], c["p"], int(c["hv"])          # hv: 0 = v1, 1 = v2, 2 = v3
    n = f["N"] if 0 < f["N"] <= p["M"] else p["M"]
    words = (8, 10, 11)[hv]
    e = {
        "version": 1 + hv, "header_words": words, "header_bytes": 8 * words, "known": True,
        "motor_port_built": True, "first_frame": bool(f["first"]),
        "last_frame": p["F"] != 0 and f["fnum"] + 1 == p["F"], "dropped_before": bool(f["drop_before"]),
        "scan_mode": 0, "frame_number": f["fnum"], "capture_number": p["cap"], "scan_point": 0,
        "time_ticks": 2 * int(f["t0"]), "encoder_start": g["enc"], "encoder_end": g["enc_e"],
        "acc_num": p["acc_num"], "log2_m": p["M"].bit_length() - 1, "log2_spare_range_bin_num": p["S"].bit_length() - 1,
        "acc_shift": p["acc_shift"], "out_shift": min(f["sh"], 3), "acc_flip": 2 * p["flip"],
        "range_gain": p["range_gain"], "subc_alloc_mode": p["subc_mode"], "cfar": not p["win_en"],
        "blackman": bool(g.get("wty", 0)),
        "out_frame_step": p["step4"], "window_index": min(f["widx"], 15),
        "channel": f["ch"] if f["ch"] < 16 else 255, "all_channels": f["ch"] >= 16,
        "motor_ready_start": bool(g["rdy"]), "motor_ready_end": bool(g["rdy_e"]),
        "motor_pending_start": g["pend"] != 0, "motor_pending_end": g["pend_e"] != 0, "motor_status_end": g["stat"],
        "first_doppler_bin": -(n // 2), "doppler_bins": n, "range_start": f["rs"], "range_bins_sent": p["nsent"],
        "pattern_state": 0, "acc_sat_cnt": min(g["accsat"], 65535), "gain_sat_cnt": min(g["gainsat"], 65535),
        "out_sat_cnt": min(p["satrun"], 65535), "frame_drop_cnt": min(g["drop"], 65535),
        "motor_cmd_count": g["cmd"], "temperature": g["temp"],
    }
    if hv >= 1:
        e.update({
            "tx_gain": list(g["txg"]), "rx_gain_shift": [x & 15 for x in g["rxsh"]],
            "range_gain_rx": [x & 7 for x in g["rgu"]], "tx_gain_mode": bool(g["gm"] % 2),
            "tx_protection": any(x & 2 for x in g["txhf"]), "tx_measuring": any(x & 1 for x in g["txhf"]),
            "rx_analog": [(int(g["anrx"]) >> (8 * k)) & 255 for k in range(4)], "tx_analog": g["antx"],
            "doppler_gain": 0, "tx_over_cnt": min(sum(min(x, 65535) for x in g["txov"]), 65535),
        })
    if hv == 2:
        e["cal_id"] = g["cid"]
    return e


def test_vectors():
    meta = json.load(open(os.path.join(HERE, "testvec", "fh_cases.json")))
    cases = meta["cases"] if isinstance(meta["cases"], list) else [meta["cases"]]
    print("vectors: %d cases from %s (implementation %s)" % (len(cases), meta["source"], meta["impl_commit"]))
    versions = set()
    for c in cases:
        buf = open(os.path.join(HERE, "testvec", "fh_%s.bin" % c["name"]), "rb").read()
        h = fh.parse_header(buf)
        exp = expected(c)
        check("%s: %d bytes = header length" % (c["name"], len(buf)), len(buf) == exp["header_bytes"])
        bad = ["%s: got %r, expected %r" % (k, h.get(k), v) for k, v in exp.items() if h.get(k) != v]
        check("%s: %d fields: %s" % (c["name"], len(exp), "; ".join(bad)), not bad)
        check("%s: time_s" % c["name"], abs(h["time_s"] - exp["time_ticks"] / 491.52e6) < 1e-12)
        if not c["hv"]:
            check("%s: no v2 fields in v1" % c["name"], "tx_gain" not in h)
        if c["hv"] < 2:
            check("%s: no cal_id before v3" % c["name"], "cal_id" not in h)
        versions.add(h["version"])
    check("versions 1, 2 and 3 covered", versions == {1, 2, 3})
    check("Blackman bit both ways", {bool(c["g"].get("wty", 0)) for c in cases} == {False, True})
    return cases


def test_stream(cases):
    """Headers at offsets in one buffer, each skipped by its own length (cells between them)."""
    bufs = [open(os.path.join(HERE, "testvec", "fh_%s.bin" % c["name"]), "rb").read() for c in cases]
    stream, offs = b"", []
    for k, b in enumerate(bufs):
        offs.append(len(stream))
        stream += b + bytes([k]) * (24 * (k + 1))          # fake cells of different lengths
    for k, (o, b) in enumerate(zip(offs, bufs)):
        h = fh.parse_header(stream, o)
        check("stream %d: header at %d, length %d" % (k, o, len(b)), h["header_bytes"] == len(b))
        check("stream %d: cells start at offset + byte 6 x 8" % k,
              stream[o + h["header_bytes"]] == k and fh.header_length(stream, o) == len(b))


OWN = ("version", "header_words", "header_bytes", "known", "cal_id")    # the fields that may differ between versions


def longer(b2, version, words, tail):
    """The v2 header b2 with another version and length (bytes 4-6) and more bytes after word 9."""
    b = bytearray(b2) + tail
    struct.pack_into("<HB", b, 4, version, words)
    return bytes(b)


def test_v3(cases):
    """Cal_Id values 0, 1, 0x1234, 65535 on the encoder's v2 bytes made into v3 (the encoder's own v3 is in test_vectors)."""
    for c in [c for c in cases if c["hv"] == 1]:
        b2 = open(os.path.join(HERE, "testvec", "fh_%s.bin" % c["name"]), "rb").read()
        h2 = fh.parse_header(b2)
        check("%s: no cal_id in v2" % c["name"], "cal_id" not in h2)
        for cal in (0, 1, 0x1234, 65535):
            b3 = longer(b2, 3, 11, bytes([cal & 255, cal >> 8, 0, 0, 0, 0, 0, 0]))     # u16 little endian + 6 zeros
            h3 = fh.parse_header(b3 + b"cells")
            check("%s as v3: known, 88 bytes" % c["name"], h3["known"] and h3["version"] == 3 and h3["header_bytes"] == 88)
            check("%s as v3: cal_id %d, got %r" % (c["name"], cal, h3.get("cal_id")), h3.get("cal_id") == cal)
            check("%s as v3: words 0-9 as in v2" % c["name"],
                  all(h3[k] == h2[k] for k in h2 if k not in OWN + ("frame_bytes",)))
        check("%s as v3: truncated in word 10" % c["name"], raises(fh.HeaderError, fh.parse_header, b3[:84]))
    h = fh.parse_header(longer(b2, 3, 10, b""))
    check("version 3 with 10 words: not known, no cal_id", not h["known"] and "cal_id" not in h)


def make_v4(b3, end=0, flags2=0, motor=0x83, tag=0xDEADBEEF, kept=70001, planned=80000, drops=70000, length=None):
    """A v4 header from the encoder's v3 bytes, by the draft layout (architecture FH 4.4)."""
    b = bytearray(b3[:88]) + bytes(24)
    struct.pack_into("<HB", b, 4, 4, 14)
    if end:
        struct.pack_into("<H", b, 46, 0)
    n_dop, n_rng = struct.unpack_from("<H", b, 42)[0], struct.unpack_from("<H", b, 46)[0]
    size = max(576, 112 + (64 * n_dop * n_rng if b[38] == 255 else 8 * ((n_dop * n_rng + 1) // 2)))   # shortest packet
    struct.pack_into("<BBIIIIII", b, 82, end | flags2, motor, tag, kept, planned, size if length is None else length, drops, 0)
    struct.pack_into("<I", b, 108, zlib.crc32(bytes(b[:108])) & 0xFFFFFFFF)
    return bytes(b)


def test_v4(cases):
    for c in [c for c in cases if c["hv"] == 2]:
        b3 = open(os.path.join(HERE, "testvec", "fh_%s.bin" % c["name"]), "rb").read()
        h3, h4 = fh.parse_header(b3), fh.parse_header(make_v4(b3, flags2=2))
        check("%s as v4: known, 112 bytes" % c["name"], h4["known"] and h4["header_bytes"] == 112)
        check("%s as v4: bytes 0-81 as in v3" % c["name"],
              all(h4[k] == h3[k] for k in h3 if k not in ("version", "header_words", "header_bytes", "frame_bytes")))
        want = {"end_record": False, "open_length": True, "ended_by_stop": False, "ended_by_error": False, "motor_mode": 3,
                "motor_mode_valid": True, "host_tag": 0xDEADBEEF, "kept_number": 70001, "planned_frames": 80000,
                "chip_drops": 70000, "frame_bytes": max(576, h3["frame_bytes"] + 24)}
        check("%s as v4: new fields" % c["name"], all(h4[k] == v for k, v in want.items()))
        end = fh.parse_header(make_v4(b3, end=1, flags2=4 | 8))
        check("%s: end record" % c["name"], end["end_record"] and end["ended_by_stop"] and end["ended_by_error"]
              and not end["open_length"] and end["frame_bytes"] == 576 and end["cell_bytes"] == 0 and end["range_bins_sent"] == 0)
        check("%s: wrong length field" % c["name"], raises(fh.HeaderCheckError, fh.parse_header, make_v4(b3, length=4096)))
        check("%s: end record of 112 bytes refused" % c["name"], raises(fh.HeaderCheckError, fh.parse_header, make_v4(b3, end=1, length=112)))
        b = bytearray(make_v4(b3))                                  # bytes 104-107: free now, planned "loading number" (u32)
        struct.pack_into("<I", b, 104, 0xFFFFFFFF)
        struct.pack_into("<I", b, 108, zlib.crc32(bytes(b[:108])) & 0xFFFFFFFF)
        check("%s as v4: any value at byte 104 accepted" % c["name"], fh.parse_header(bytes(b)) == fh.parse_header(make_v4(b3)))
        missed = 0
        good = make_v4(b3)
        for bit in range(8 * 112):
            g = bytearray(good)
            g[bit // 8] ^= 1 << (bit % 8)
            try:
                missed += fh.parse_header(bytes(g) + bytes(2048))["known"]
            except fh.HeaderError:
                pass
        check("%s as v4: every single wrong bit is refused (%d missed)" % (c["name"], missed), missed == 0)
        bad = bytearray(good)
        bad[90] ^= 1
        stream = bytes(bad) + b"xRHDRyy" * 9 + good                 # damaged header, chance magic words, good header
        check("%s: find_header" % c["name"], fh.find_header(stream) == len(stream) - 112
              and fh.find_header(stream, len(stream) - 111) == -1)
    # shortest packet: fill below 116 cells with one channel, below 8 cells with 16 channels; none in v1 to v3
    b3 = open(os.path.join(HERE, "testvec", "fh_%s.bin" % [c for c in cases if c["hv"] == 2][0]["name"]), "rb").read()
    packets = []
    for ch, n_dop, n_rng, cell_bytes, size in ((2, 1, 114, 456, 576), (2, 1, 116, 464, 576), (2, 1, 117, 472, 584),
                                               (255, 1, 7, 448, 576), (255, 1, 8, 512, 624), (255, 1, 1, 64, 576)):
        b = bytearray(b3)
        b[38] = ch
        struct.pack_into("<H", b, 42, n_dop)
        struct.pack_into("<H", b, 46, n_rng)
        h, old = fh.parse_header(make_v4(b)), fh.parse_header(bytes(b))
        check("channel %d, %d cells: packet %d bytes" % (ch, n_dop * n_rng, size), (h["cell_bytes"], h["frame_bytes"]) == (cell_bytes, size))
        check("v3, channel %d, %d cells: no fill" % (ch, n_dop * n_rng), old["frame_bytes"] == 88 + cell_bytes)
        packets.append(make_v4(b) + b"\x55" * cell_bytes + bytes(size - 112 - cell_bytes))
    packets.append(make_v4(b3, end=1) + bytes(464))
    stream, at, ends = b"".join(packets), 0, []
    while at < len(stream):
        h = fh.parse_header(stream, at)
        at += h["frame_bytes"]
        ends.append(h["end_record"])
    check("stream of filled packets: walked by frame_bytes to its end", at == len(stream) and ends == [False] * 6 + [True])
    # frame_bytes for one channel, odd cell count: filled to 8 bytes (every version)
    b1 = bytearray(open(os.path.join(HERE, "testvec", "fh_v1_ch3_first.bin"), "rb").read())
    struct.pack_into("<HHH", b1, 42, 5, 0, 7)
    check("one channel, 5 x 7 cells: 64 + 144 bytes", fh.parse_header(bytes(b1))["frame_bytes"] == 208)


def test_later_version(cases):
    v2 = [c for c in cases if c["hv"] == 1][0]
    b2 = open(os.path.join(HERE, "testvec", "fh_%s.bin" % v2["name"]), "rb").read()
    h2, h4 = fh.parse_header(b2), fh.parse_header(longer(b2, 5, 12, struct.pack("<H6xQ", 77, 2 ** 64 - 1)))
    check("v5 (12 words): header_bytes 96", h4["header_bytes"] == 96 and h4["version"] == 5)
    check("v5: not known, words 0-10 decoded",
          not h4["known"] and h4["cal_id"] == 77 and all(h4[k] == h2[k] for k in h2 if k not in OWN + ("frame_bytes",)))
    b2b = bytearray(b2); struct.pack_into("<HB", b2b, 4, 1, 10)
    check("version 1 with 10 words: skipped by byte 6, not known", fh.parse_header(bytes(b2b))["header_bytes"] == 80
          and not fh.parse_header(bytes(b2b))["known"] and "tx_gain" not in fh.parse_header(bytes(b2b)))


def raises(exc, func, *args):
    try:
        func(*args)
    except exc:
        return True
    except Exception:
        return False
    return False


def test_bad(cases):
    b1 = open(os.path.join(HERE, "testvec", "fh_%s.bin" % cases[0]["name"]), "rb").read()
    snap = b"RSNP" + b1[4:]
    check("RSNP: SnapshotHeader", raises(fh.SnapshotHeader, fh.parse_header, snap))
    check("bad magic: HeaderError", raises(fh.HeaderError, fh.parse_header, b"XXXX" + b1[4:]))
    check("bad magic is not a snapshot", not raises(fh.SnapshotHeader, fh.parse_header, b"XXXX" + b1[4:]))
    short = bytearray(b1); short[6] = 7
    check("length 7 words: HeaderError", raises(fh.HeaderError, fh.parse_header, bytes(short)))
    check("truncated header: HeaderError", raises(fh.HeaderError, fh.parse_header, b1[:40]))
    check("fewer than 8 bytes: HeaderError", raises(fh.HeaderError, fh.parse_header, b1[:5]))
    check("magic bytes spell RHDR", b1[:4] == b"RHDR")


if __name__ == "__main__":
    cs = test_vectors()
    test_stream(cs)
    test_v3(cs)
    test_v4(cs)
    test_later_version(cs)
    test_bad(cs)
    print("=== %d passed, %d failed" % (PASS, FAIL))
    sys.exit(FAIL)
