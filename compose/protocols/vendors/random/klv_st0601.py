"""MISB ST 0601 (UAS Datalink Local Set) KLV: split a byte stream into packets and decode the common items.

STANAG 4609 full-motion video carries this metadata next to the H.264/H.265 video: where the camera is, where it looks, when. Only the items a
console wants to show are decoded (the full standard has well over a hundred). A value the sender marks "invalid" (0x8000 and the like) is left out,
and a packet whose checksum does not match is still decoded but flagged (`checksum_ok: false`), because a damaged packet is better shown than hidden.
Nothing here writes or sends KLV.
"""

from __future__ import annotations

import datetime

UNIVERSAL_KEY = bytes.fromhex("060E2B34020B01010E01030101000000")
MAX_PACKET = 65535


def split_packets(buf: bytes) -> tuple[list[bytes], bytes]:
    """Cut `buf` into complete ST 0601 packets (key, BER length, value). Returns (packets, unconsumed tail). Bytes before a key are dropped."""
    packets = []
    while True:
        at = buf.find(UNIVERSAL_KEY)
        if at < 0:
            return packets, buf[-(len(UNIVERSAL_KEY) - 1):]
        buf = buf[at:]
        if len(buf) < 17:
            return packets, buf
        first = buf[16]
        if first < 0x80:
            length, head = first, 17
        else:
            count = first & 0x7F
            if count == 0 or count > 3:
                buf = buf[1:]                  # not a valid BER length: this was not a key after all
                continue
            if len(buf) < 17 + count:
                return packets, buf
            length, head = int.from_bytes(buf[17:17 + count], "big"), 17 + count
        if length > MAX_PACKET:
            buf = buf[1:]
            continue
        if len(buf) < head + length:
            return packets, buf
        packets.append(buf[:head + length])
        buf = buf[head + length:]


def checksum(data: bytes) -> int:
    """The ST 0601 16-bit checksum over everything up to (not including) the two checksum bytes."""
    total = 0
    for i, byte in enumerate(data):
        total += byte << (8 * ((i + 1) % 2))
    return total & 0xFFFF


def _items(value: bytes):
    i = 0
    while i + 2 <= len(value):
        tag = value[i]
        first = value[i + 1]
        if first < 0x80:
            length, start = first, i + 2
        else:
            count = first & 0x7F
            if count == 0 or i + 2 + count > len(value):
                return
            length, start = int.from_bytes(value[i + 2:i + 2 + count], "big"), i + 2 + count
        if start + length > len(value):
            return
        yield tag, value[start:start + length]
        i = start + length


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace")[:64]


def _scaled_unsigned(raw: bytes, low: float, high: float) -> float:
    return low + int.from_bytes(raw, "big") * (high - low) / (2 ** (8 * len(raw)) - 1)


def _scaled_signed(raw: bytes, limit: float) -> float | None:
    value = int.from_bytes(raw, "big", signed=True)
    if value == -(2 ** (8 * len(raw) - 1)):         # the "invalid" marker
        return None
    return value * limit / (2 ** (8 * len(raw) - 1) - 1)


# tag -> (name, unit, decoder(raw) -> value | None); fixed lengths are enforced by the callers' size check below
_TAGS = {
    3: ("mission_id", "", lambda r: _text(r)),
    4: ("tail_number", "", lambda r: _text(r)),
    5: ("platform_heading", "deg", lambda r: _scaled_unsigned(r, 0, 360)),
    6: ("platform_pitch", "deg", lambda r: _scaled_signed(r, 20)),
    7: ("platform_roll", "deg", lambda r: _scaled_signed(r, 50)),
    10: ("platform", "", lambda r: _text(r)),
    11: ("image_sensor", "", lambda r: _text(r)),
    12: ("coordinate_system", "", lambda r: _text(r)),
    13: ("sensor_lat", "deg", lambda r: _scaled_signed(r, 90)),
    14: ("sensor_lon", "deg", lambda r: _scaled_signed(r, 180)),
    15: ("sensor_alt_msl", "m", lambda r: _scaled_unsigned(r, -900, 19000)),
    16: ("hfov", "deg", lambda r: _scaled_unsigned(r, 0, 180)),
    17: ("vfov", "deg", lambda r: _scaled_unsigned(r, 0, 180)),
    18: ("sensor_rel_azimuth", "deg", lambda r: _scaled_unsigned(r, 0, 360)),
    19: ("sensor_rel_elevation", "deg", lambda r: _scaled_signed(r, 180)),
    20: ("sensor_rel_roll", "deg", lambda r: _scaled_unsigned(r, 0, 360)),
    21: ("slant_range", "m", lambda r: _scaled_unsigned(r, 0, 5_000_000)),
    23: ("frame_center_lat", "deg", lambda r: _scaled_signed(r, 90)),
    24: ("frame_center_lon", "deg", lambda r: _scaled_signed(r, 180)),
    25: ("frame_center_alt", "m", lambda r: _scaled_unsigned(r, -900, 19000)),
    65: ("uas_ls_version", "", lambda r: int.from_bytes(r, "big")),
}
_FIXED = {5: 2, 6: 2, 7: 2, 13: 4, 14: 4, 15: 2, 16: 2, 17: 2, 18: 4, 19: 4, 20: 4, 21: 4, 23: 4, 24: 4, 25: 2, 65: 1}


def decode(packet: bytes) -> dict:
    """Decode one packet into {"checksum_ok", "time", "values": {name: number or text}, "units": {name: unit}}. Never raises on damaged input."""
    out = {"checksum_ok": False, "time": None, "values": {}, "units": {}}
    if len(packet) < 18 or not packet.startswith(UNIVERSAL_KEY):
        return out
    first = packet[16]
    value = packet[17:] if first < 0x80 else packet[17 + (first & 0x7F):]
    for tag, raw in _items(value):
        if tag == 1 and len(raw) == 2:
            out["checksum_ok"] = checksum(packet[:len(packet) - 2]) == int.from_bytes(raw, "big")
        elif tag == 2 and len(raw) == 8:
            micro = int.from_bytes(raw, "big")
            try:
                out["time"] = datetime.datetime.fromtimestamp(micro / 1e6, datetime.timezone.utc).isoformat(timespec="milliseconds")
            except (OverflowError, OSError, ValueError):
                pass
        elif tag in _TAGS and (tag not in _FIXED or len(raw) == _FIXED[tag]):
            name, unit, fn = _TAGS[tag]
            number = fn(raw)
            if number is not None:
                out["values"][name] = round(number, 6) if isinstance(number, float) else number
                if unit:
                    out["units"][name] = unit
    return out
