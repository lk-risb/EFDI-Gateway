"""Is a key carrying video? Decide from the payloads themselves, with no declaration from the publisher.

Four shapes are recognised:
  * H.264 or H.265 as Annex B: every message holds NAL units behind `00 00 01` / `00 00 00 01` start codes. The two codecs share the start code and differ in
    the NAL header (1 byte for H.264, 2 for H.265), so each NAL is checked against both readings and a codec is dropped the first time a NAL is invalid for
    it. Parameter sets settle it (an H.264 SPS `0x67` is not a valid H.265 NAL, an H.265 VPS `0x40 0x01` is not a valid H.264 NAL); a stream of slices only
    stays undecided and is never started.
  * Motion JPEG: every message is a whole JPEG (`ff d8 ff` ... `ff d9`).
  * An MPEG transport stream (STANAG 4609, what most drones send): whole 188-byte packets. Its program map names the codec, about once a second.
Nothing is decided on one message: a codec needs `CONFIRM_MESSAGES` messages that all fit it, so a stray binary payload that happens to start with a start code
is not taken for video. A key that fits nothing (or both after `GIVE_UP_MESSAGES`) is rejected.
"""

from __future__ import annotations

CONFIRM_MESSAGES = 3
GIVE_UP_MESSAGES = 40
TS_GIVE_UP_MESSAGES = 5000                                    # a drone sends hundreds of small messages between two key frames
_KEY_START = {"h264": (b"\x00\x00\x01\x67", b"\x00\x00\x01\x47", b"\x00\x00\x01\x27"), "h265": (b"\x00\x00\x01\x40\x01", b"\x00\x00\x01\x42\x01")}      # parameter sets
_H264_OK = frozenset({1, 5, 6, 7, 8, 9})                       # slice, IDR slice, SEI, SPS, PPS, access unit delimiter
_H265_OK = frozenset(set(range(0, 10)) | set(range(16, 22)) | {32, 33, 34, 35, 39, 40})      # slices, IRAP, VPS, SPS, PPS, AUD, SEI


def looks_like_video(payload: bytes) -> bool:
    """Cheap check for the hot path: only a payload that starts like Annex B or a JPEG is worth a Detector."""
    return payload[:3] == b"\x00\x00\x01" or payload[:4] == b"\x00\x00\x00\x01" or payload[:3] == b"\xff\xd8\xff" or is_ts(payload)


def is_ts(payload: bytes) -> bool:
    return payload[:1] == b"\x47" and len(payload) % 188 == 0 and all(payload[i] == 0x47 for i in range(0, len(payload), 188))


def ts_codec(payload: bytes) -> str | None:
    """The video codec the program map in these transport-stream packets names, None when there is no map (or no video of ours) in them."""
    for at in range(0, len(payload), 188):
        packet = payload[at:at + 188]
        if not packet[1] & 0x40 or not packet[3] & 0x10:
            continue
        body = packet[4 + (packet[4] + 1 if packet[3] & 0x20 else 0):]
        body = body[body[0] + 1:] if body else b""              # the pointer field
        if len(body) < 12 or body[0] != 0x02:                   # 2 = a program map
            continue
        end = min(len(body), 3 + ((body[1] & 0x0F) << 8 | body[2])) - 4
        i = 12 + ((body[10] & 0x0F) << 8 | body[11])
        while i + 5 <= end:
            if body[i] in (0x1B, 0x24):
                return "h264" if body[i] == 0x1B else "h265"
            i += 5 + ((body[i + 3] & 0x0F) << 8 | body[i + 4])
    return None


def nal_units(data: bytes) -> list[bytes]:
    """The NAL units of an Annex B access unit (start codes removed); empty when it does not start with one."""
    if not (data[:3] == b"\x00\x00\x01" or data[:4] == b"\x00\x00\x00\x01"):
        return []
    units, start, i, n = [], None, 0, len(data)
    while i + 2 < n:
        if data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 1:
            if start is not None:
                units.append(data[start:i].rstrip(b"\x00"))
            start, i = i + 3, i + 3
        else:
            i += 1
    if start is not None:
        units.append(data[start:].rstrip(b"\x00"))
    return [u for u in units if u]


def h264_valid(nal: bytes) -> bool:
    return nal[0] & 0x80 == 0 and (nal[0] & 0x1F) in _H264_OK


def h265_valid(nal: bytes) -> bool:
    if len(nal) < 2 or nal[0] & 0x80:
        return False
    layer = ((nal[0] & 1) << 5) | (nal[1] >> 3)
    return ((nal[0] >> 1) & 0x3F) in _H265_OK and nal[1] & 7 != 0 and layer == 0


def is_jpeg(payload: bytes) -> bool:
    return payload[:3] == b"\xff\xd8\xff" and payload[-2:] == b"\xff\xd9"


class Detector:
    """Feed it the payloads of one key in order; `feed` returns "h264", "h265", "mjpeg", "ts-h264", "ts-h265", "reject" or None (not sure yet)."""

    def __init__(self) -> None:
        self.h264 = self.h265 = self.jpeg = True
        self.count = 0
        self.ts: bool | None = None
        self.codec: str | None = None
        self.head: bytes | None = None                       # the message with the program map: a player needs it before the first picture

    def feed(self, payload: bytes) -> str | None:
        self.count += 1
        ts = is_ts(payload)
        if self.ts not in (None, ts):
            return "reject"
        self.ts = ts
        if ts:
            codec = ts_codec(payload)
            if codec:
                self.codec, self.head = codec, payload
            # Start at a key frame: a player cannot begin with a picture that needs earlier ones.
            if self.codec and self.count >= CONFIRM_MESSAGES and any(mark in payload for mark in _KEY_START[self.codec]):
                return "ts-" + self.codec
            return "reject" if self.count >= TS_GIVE_UP_MESSAGES else None
        if not is_jpeg(payload):
            self.jpeg = False
        units = nal_units(payload)
        if not units or not all(h264_valid(u) for u in units):
            self.h264 = False
        if not units or not all(h265_valid(u) for u in units):
            self.h265 = False
        live = [name for name, ok in (("h264", self.h264), ("h265", self.h265), ("mjpeg", self.jpeg)) if ok]
        if not live:
            return "reject"
        if len(live) == 1 and self.count >= CONFIRM_MESSAGES:
            return live[0]
        if self.count >= GIVE_UP_MESSAGES:
            return "reject"                      # still both H.264 and H.265 after all this: only slices, no parameter sets
        return None
