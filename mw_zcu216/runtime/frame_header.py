"""Frame header FH 4.2 of the window_if output stage: header v1 (8 words), v2 (10 words, gain control),
v3 (11 words, calibration identifier) and v4 (14 words, loss counting; PROVISIONAL).

Layout: ofdm_radar-impl_simhdl-dsp_radar, mimo_ofdm_radar/docs/window_if_output_stage.html (bytes 0-63) and
window_if_gain_control_hw.html chapter 7 (bytes 64-79); word 10 of v3: bytes 80-81 Cal_Id (u16), 82-87 zero.
v4: bytes 82-111 from mimo_ofdm_radar-architecture docs/frame_header_encoder.html 4.4 (0d35df4, 07cf69d). Not final until the
implementation's hardware review is done; not yet checked against its encoder.
Little-endian. A frame is the header, then its cells.

Rules:
- Always skip the header by its own length (byte 6, in 64-bit words), never by a fixed 8 words.
- Version 1 has length 8, version 2 length 10, version 3 length 11, version 4 length 14; each starts with the fields of
  the one before (v4 uses the bytes 82-87 that are zero in v3).
- A v4 header with a wrong check (CRC-32) raises HeaderCheckError: none of its fields can be trusted. Use
  find_header to go to the next good one. The check covers the header only, not the cells.
- A v4 packet has at least 576 bytes, filled with zeros at the end. 'frame_bytes' includes the fill (go to the next
  packet with it), 'cell_bytes' does not (read the cells with it).
- An end record (v4, 'end_record') is not a frame: no cells, its kept_number is the capture's total.
- A later version (5+) with length 8 or more is accepted: the known words are decoded and 'known' is False.
- Cal_Id not 0: the IP applied that calibration set, so software must not apply a calibration to the frame again.

Standard library only; runs on Python 3.7 (the board's) and later.

    from frame_header import parse_header
    h = parse_header(buf, offset)          # dict; h["header_bytes"] = where the frame's cells start
"""
import struct
import zlib

MAGIC = 0x52444852                         # bytes "RHDR"
SNAPSHOT_MAGIC = 0x504E5352                # bytes "RSNP": time-domain snapshot (proposed, AC 6), not a frame
TICK_HZ = 491.52e6                         # unit of the time field: +2 per clock of 245.76 MHz

_W0_7 = struct.Struct("<IHBBIHHQiiHBBBBBBhHHHIHHHHHH")   # bytes 0-63
_W8_9 = struct.Struct("<4BHHIBBH")                       # bytes 64-79 (version 2 and later)
_W10 = struct.Struct("<H6x")                             # bytes 80-87 (version 3 and later)
_V4 = struct.Struct("<BBIIIIIII")                        # bytes 82-111 (version 4 and later)
assert _W0_7.size == 64 and _W8_9.size == 16 and _W10.size == 8 and _V4.size == 30
WORDS = {1: 8, 2: 10, 3: 11, 4: 14}                            # header length of each known version
MIN_PACKET_V4 = 576                        # bytes: a shorter packet can stop the ADI axi_dmac for good (FH 4.4)


class HeaderError(ValueError):
    """Not a frame header at this offset (wrong magic, too short, or a length below 8 words)."""


class SnapshotHeader(HeaderError):
    """A snapshot header (magic "RSNP") at this offset: not a frame; its own layout, not decoded here."""


class HeaderCheckError(HeaderError):
    """A version 4 header whose CRC-32 or frame length is wrong: damaged, do not use any field."""


def _bit(v, n):
    return bool((v >> n) & 1)


def header_length(buf, offset=0):
    """Header length in bytes (8 x byte 6), after checking the magic: where the frame's cells start."""
    if len(buf) - offset < 8:
        raise HeaderError("fewer than 8 bytes at offset %d" % offset)
    magic, version, words = struct.unpack_from("<IHB", buf, offset)
    if magic == SNAPSHOT_MAGIC:
        raise SnapshotHeader("snapshot header (RSNP) at offset %d, not a frame" % offset)
    if magic != MAGIC:
        raise HeaderError("magic 0x%08X at offset %d, expected 0x%08X ('RHDR')" % (magic, offset, MAGIC))
    if words < 8:
        raise HeaderError("header length %d words (byte 6) at offset %d, at least 8 expected" % (words, offset))
    return 8 * words


def parse_header(buf, offset=0):
    """Decode the frame header at buf[offset:]. Returns a dict (field names as in the design notes)."""
    nbytes = header_length(buf, offset)
    if len(buf) - offset < nbytes:
        raise HeaderError("header of %d bytes at offset %d, only %d bytes left" % (nbytes, offset, len(buf) - offset))
    (magic, version, words, flags, frame_number, capture_number, scan_point, time_ticks, enc_start, enc_end,
     acc_num, sizes, shifts, range_stage, step_window, channel, motor, first_dop, n_dop, range_start,
     range_sent, pattern, acc_sat, gain_sat, out_sat, drop_cnt, motor_cmd, temperature) = _W0_7.unpack_from(buf, offset)
    h = {
        "version": version,
        "header_words": words,
        "header_bytes": nbytes,
        "known": WORDS.get(version) == words,
        # byte 7
        "flags": flags,
        "motor_port_built": _bit(flags, 0),
        "first_frame": _bit(flags, 1),            # first frame after the trigger
        "last_frame": _bit(flags, 2),             # last frame of the capture (frame number + 1 = RadarMat_FrameNum)
        "dropped_before": _bit(flags, 3),         # frames dropped since the header before
        "scan_mode": (flags >> 4) & 7,
        "frame_number": frame_number,             # frames started at the write side since the trigger
        "capture_number": capture_number,         # trigger rising edges since the reset, wraps at 65535
        "scan_point": scan_point,
        "time_ticks": time_ticks,                 # units of 1/491.52 MHz since the reset
        "time_s": time_ticks / TICK_HZ,
        "encoder_start": enc_start,               # App_MotorEncodeLive at the frame start / end
        "encoder_end": enc_end,
        "acc_num": acc_num,
        "log2_m": sizes & 15,
        "log2_spare_range_bin_num": sizes >> 4,
        "acc_shift": shifts & 15,
        "out_shift": (shifts >> 4) & 3,
        "acc_flip": shifts >> 6,
        "range_gain": range_stage & 7,
        "subc_alloc_mode": (range_stage >> 3) & 7,
        "cfar": _bit(range_stage, 6),             # = not Window_Enable
        "blackman": _bit(range_stage, 7),         # RangeWin_Type x3A0: 0 Hamming, 1 Blackman range window
        "out_frame_step": step_window & 15,
        "window_index": step_window >> 4,
        "channel": channel,                       # 255 = all 16 channels
        "all_channels": channel == 255,
        "motor_ready_start": _bit(motor, 0),
        "motor_ready_end": _bit(motor, 1),
        "motor_pending_start": _bit(motor, 2),
        "motor_pending_end": _bit(motor, 3),
        "motor_status_end": (motor >> 4) & 3,
        "first_doppler_bin": first_dop,           # -floor(N/2)
        "doppler_bins": n_dop,                    # N Doppler bins sent per range bin
        "range_start": range_start,               # Out_RangeStart
        "range_bins_sent": range_sent,
        "pattern_state": pattern,
        "acc_sat_cnt": acc_sat,                   # held at 65535
        "gain_sat_cnt": gain_sat,
        "out_sat_cnt": out_sat,                   # clipped words of all frames read before this one, since Stat_Clear
        "frame_drop_cnt": drop_cnt,
        "motor_cmd_count": motor_cmd,             # App_MotorCmdCmpl
        "temperature": temperature,               # Hdr_Temperature
    }
    if version >= 2 and words >= 10:
        tx0, tx1, tx2, tx3, rxsh, f70, rx_analog, tx_analog, dop_gain, tx_over = _W8_9.unpack_from(buf, offset + 64)
        h.update({
            "tx_gain": [tx0, tx1, tx2, tx3],                              # Tx gain in use, Tx1..Tx4
            "rx_gain_shift": [(rxsh >> (4 * k)) & 15 for k in range(4)],  # RX1..RX4
            "range_gain_rx": [(f70 >> (3 * k)) & 7 for k in range(4)],    # Range_Gain in use, RX1..RX4
            "tx_gain_mode": _bit(f70, 12),                                # Tx_GainMode bit 0
            "tx_protection": _bit(f70, 13),                               # protection or recovery (any Tx)
            "tx_measuring": _bit(f70, 14),                                # measuring capture (any Tx)
            "rx_analog": [(rx_analog >> (8 * k)) & 255 for k in range(4)],  # Hdr_RxAnalog, RX1..RX4
            "tx_analog": tx_analog,                                       # Hdr_TxAnalog
            "doppler_gain": dop_gain,                                     # 0: not built
            # Running count of samples over the |z| ceiling, all Tx, from the capture start to this frame's end
            # (held at 65535). The last frame is NOT the capture's total: that is the readback (item 8 over Tx).
            "tx_over_cnt": tx_over,
        })
    if version >= 3 and words >= 11:
        # Calibration set the IP applied in this capture (register x398); 0 = none. v1 and v2 do not say: no key.
        h["cal_id"], = _W10.unpack_from(buf, offset + 80)
    # Whole frame in bytes, header and cells. One channel: two cells per 8-byte word, an odd last one is filled up.
    cells = n_dop * range_sent
    h["cell_bytes"] = 64 * cells if channel == 255 else 8 * ((cells + 1) // 2)
    h["frame_bytes"] = nbytes + h["cell_bytes"]
    if version >= 4:
        h["frame_bytes"] = max(h["frame_bytes"], MIN_PACKET_V4)
    if version >= 4 and words >= 14:
        flags2, motor_mode, tag, kept, planned, frame_bytes, drops, _, crc = _V4.unpack_from(buf, offset + 82)
        if h["known"]:                            # a later version may have its check elsewhere
            if zlib.crc32(bytes(buf[offset:offset + 108])) & 0xFFFFFFFF != crc:
                raise HeaderCheckError("wrong header check (CRC-32) at offset %d" % offset)
            if frame_bytes != h["frame_bytes"]:
                raise HeaderCheckError("frame length field %d at offset %d, but the sizes give %d"
                                       % (frame_bytes, offset, h["frame_bytes"]))
        h.update({
            "end_record": _bit(flags2, 0),
            "open_length": _bit(flags2, 1),       # capture without a set length
            "ended_by_stop": _bit(flags2, 2),
            "ended_by_error": _bit(flags2, 3),
            "motor_mode": motor_mode & 7,
            "motor_mode_valid": _bit(motor_mode, 7),
            "host_tag": tag,                      # new for every capture; with capture_number it names the capture
            "kept_number": kept,                  # +1 per frame that should reach the host; end record: the total
            "planned_frames": planned,            # 0 = no set length
            "frame_bytes": frame_bytes,
            "chip_drops": drops,                  # discarded in the chip since the trigger (u32; frame_drop_cnt holds)
        })
    return h


def parse_packet(buf, offset=0):
    """As parse_header, but also for a raw record (magic "RSNP", version 4; window_if_snapshot.html chapter 3): then with
    'snapshot' = rx, tx (recorded or not), tap, mode, cut, start, bins, symbols. A cell has 64 bytes in both kinds."""
    b = bytearray(buf[offset:offset + 112])
    if len(b) < 112 or struct.unpack_from("<I", b)[0] != SNAPSHOT_MAGIC:
        return parse_header(buf, offset)
    if struct.unpack_from("<HB", b, 4) != (4, 14):
        raise HeaderError("raw record with an unknown header")
    if zlib.crc32(bytes(b[:108])) != struct.unpack_from("<I", b, 108)[0]:
        raise HeaderCheckError("damaged header of a raw record")
    info, m, start = struct.unpack_from("<H", b, 32)[0], 1 << (b[34] & 15), struct.unpack_from("<I", b, 48)[0]
    bins = 0 if b[82] & 1 else struct.unpack_from("<H", b, 46)[0]
    struct.pack_into("<I", b, 0, MAGIC)                      # the other fields and the length are those of a frame with bins x m cells
    b[38] = 255
    struct.pack_into("<HHH", b, 42, m, 0, bins)
    struct.pack_into("<I", b, 108, zlib.crc32(bytes(b[:108])))
    h = parse_header(bytes(b))
    h["snapshot"] = dict(rx=info & 15 == 15, tx=info >> 4 & 15 == 15, tap=info >> 8 & 1, mode=info >> 9 & 3, cut=bool(info >> 11 & 1),
                         start=start, bins=bins, symbols=m)
    return h


def find_header(buf, offset=0):
    """Offset of the next good header of a known version at or after offset, or -1. In a v4 stream the check makes
    this safe; before v4 the magic can also occur by chance in the cells."""
    magic = struct.pack("<I", MAGIC)
    while True:
        offset = buf.find(magic, offset)
        if offset < 0:
            return -1
        try:
            if parse_header(buf, offset)["known"]:
                return offset
        except HeaderError:
            pass
        offset += 1
