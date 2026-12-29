"""MISB ST 0601 KLV: packet splitting, checksum and the common items."""

import pathlib
import struct
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose"))

from protocols.vendors.random import klv_st0601 as klv  # noqa: E402


def item(tag, val):
    return bytes([tag, len(val)]) + val


def packet(lat=54.6872, lon=25.2797, alt=120.0, extra=b"", bad_checksum=False):
    body = b"".join([
        item(2, struct.pack(">Q", 1_762_000_000_123_000)),
        item(10, b"EFDI-TEST"),
        item(13, struct.pack(">i", int(lat / 90.0 * 0x7FFFFFFF))),
        item(14, struct.pack(">i", int(lon / 180.0 * 0x7FFFFFFF))),
        item(15, struct.pack(">H", int((alt + 900) / 19900.0 * 0xFFFF))),
        item(65, bytes([17])),
    ]) + extra
    pre = klv.UNIVERSAL_KEY + bytes([len(body) + 4]) + body + bytes([1, 2])
    value = klv.checksum(pre) ^ (1 if bad_checksum else 0)
    return pre + struct.pack(">H", value)


def test_decode_common_items_and_checksum():
    out = klv.decode(packet())
    v = out["values"]
    assert out["checksum_ok"] is True
    assert out["time"].startswith("2025-11-01T") or out["time"].startswith("2025-11-02T")
    assert v["platform"] == "EFDI-TEST" and v["uas_ls_version"] == 17
    assert abs(v["sensor_lat"] - 54.6872) < 1e-4 and abs(v["sensor_lon"] - 25.2797) < 1e-4
    assert abs(v["sensor_alt_msl"] - 120.0) < 0.5
    assert out["units"]["sensor_alt_msl"] == "m"


def test_bad_checksum_is_flagged_not_hidden():
    out = klv.decode(packet(bad_checksum=True))
    assert out["checksum_ok"] is False and out["values"]["platform"] == "EFDI-TEST"


def test_invalid_marker_and_wrong_size_are_left_out():
    out = klv.decode(packet(extra=item(6, b"\x80\x00") + item(5, b"\x01")))      # pitch invalid, heading with a wrong size
    assert "platform_pitch" not in out["values"] and "platform_heading" not in out["values"]


def test_split_handles_garbage_partial_and_back_to_back_packets():
    a, b = packet(), packet(lat=54.7)
    stream = b"\x00\x01junk" + a + b + a[:30]
    packets, rest = klv.split_packets(stream)
    assert packets == [a, b] and rest == a[:30]
    packets2, rest2 = klv.split_packets(rest + a[30:])
    assert packets2 == [a] and rest2 == b""


def test_decode_never_raises_on_junk():
    assert klv.decode(b"")["values"] == {}
    assert klv.decode(klv.UNIVERSAL_KEY + b"\x05\x02\x08abc")["values"] == {}
