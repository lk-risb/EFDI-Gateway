"""Video found on any key: the detector (H.264 / H.265 / MJPEG from the payloads), and the stream manager's caps, skips and cleanup with ffmpeg faked."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose"))
sys.path.insert(0, str(ROOT / "compose" / "control"))
sys.path.insert(0, str(ROOT / "compose" / "bridges" / "vendors" / "random"))
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from protocols.vendors.random import video_detect as vd  # noqa: E402

SC = b"\x00\x00\x00\x01"
H264_AU = SC + b"\x67\x42\x00\x1e\xab" + SC + b"\x68\xce\x3c\x80" + SC + b"\x65\x88\x84\x00"
H265_AU = SC + b"\x40\x01\x0c\x01" + SC + b"\x42\x01\x01\x01" + SC + b"\x44\x01\xc0\xf1" + SC + b"\x26\x01\xaf\x08"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20 + b"\xff\xd9"


def decide(payloads):
    d = vd.Detector()
    return [d.feed(p) for p in payloads]


def test_h264_h265_and_mjpeg_are_told_apart_from_the_payloads():
    assert decide([H264_AU] * 3) == [None, None, "h264"]
    assert decide([H265_AU] * 3) == [None, None, "h265"]
    assert decide([JPEG] * 3) == [None, None, "mjpeg"]
    assert vd.nal_units(H264_AU) == [b"\x67\x42\x00\x1e\xab", b"\x68\xce\x3c\x80", b"\x65\x88\x84"]            # trailing zero bytes belong to the next start code, not to the NAL
    assert vd.nal_units(b"no start code") == [] and vd.nal_units(b"\x00\x00\x01\x41\x01") == [b"\x41\x01"]


def test_nothing_is_decided_on_one_message_or_on_random_bytes():
    assert decide([H264_AU]) == [None]
    assert decide([SC + b"\xff\xff\xff"] * 2 + [b"hello"])[-1] == "reject"            # invalid NAL, then not video at all
    assert decide([b'{"a": 1}'])[0] == "reject"
    assert vd.looks_like_video(b'{"a": 1}') is False and vd.looks_like_video(H264_AU) and vd.looks_like_video(JPEG)


def test_slices_without_parameter_sets_stay_undecided_and_are_given_up_on():
    slices = SC + b"\x26\x01\x02\x03"                       # an H.264 SEI and an H.265 IDR slice header at once: ambiguous alone
    out = decide([slices] * vd.GIVE_UP_MESSAGES)
    assert out[:-1] == [None] * (vd.GIVE_UP_MESSAGES - 1) and out[-1] == "reject"
    mixed = decide([slices, slices, H264_AU])               # one SPS settles it
    assert mixed[-1] == "h264"


def test_a_stream_that_breaks_the_pattern_is_dropped():
    assert decide([H264_AU, H264_AU, b"\x00\x00\x00\x01\x00junk"])[-1] == "reject"      # NAL type 0 is neither


# ---- the manager, with a fake stream instead of ffmpeg

from bridges.vendors.random import video_autodetect_bridge as bridge  # noqa: E402


class FakeStream:
    made: list = []

    def __init__(self, key, codec):
        self.key, self.codec, self.path, self.sent, self.last, self._dead, self.stopped = key, codec, bridge.path_for(key), [], 0.0, False, False
        FakeStream.made.append(self)

    def push(self, data):
        self.sent.append(data)
        self.last = 1e9

    def dead(self):
        return self._dead

    def stop(self):
        self.stopped = True


def manager():
    FakeStream.made = []
    return bridge.Manager(start=FakeStream)


def feed(m, key, payload, n=3):
    for _ in range(n):
        m.on_payload(key, payload, now=100.0)


def test_a_video_key_starts_one_stream_and_later_frames_go_to_it():
    m = manager()
    feed(m, "slot/efdi/air/cam1/video", H264_AU)
    assert list(m.streams) == ["slot/efdi/air/cam1/video"] and m.streams["slot/efdi/air/cam1/video"].codec == "h264"
    m.on_payload("slot/efdi/air/cam1/video", H264_AU, now=101.0)
    assert len(FakeStream.made) == 1 and len(FakeStream.made[0].sent) == 2         # the confirming frame and the next one; not three-and-a-half copies


def test_keys_that_carry_admin_control_or_reports_and_odd_sizes_are_skipped():
    m = manager()
    for key in ("@/abc/router", "slot/ctl/cmd", "slot/_meta/streams"):
        feed(m, key, H264_AU)
    m.on_payload("slot/efdi/x", b"\x00\x00\x01", now=100.0)                       # too short
    m.on_payload("slot/efdi/x", H264_AU + b"x" * (bridge.MAX_MESSAGE + 1), now=100.0)
    assert not m.streams and not FakeStream.made


def test_the_stream_caps_and_the_conversion_cap_hold_and_a_rejected_key_is_left_alone_for_a_minute(monkeypatch):
    monkeypatch.setattr(bridge, "MAX_STREAMS", 3)
    monkeypatch.setattr(bridge, "MAX_CONVERT", 1)
    m = manager()
    feed(m, "k/h265-a", H265_AU)
    feed(m, "k/h265-b", H265_AU)                         # second conversion: over the conversion cap
    feed(m, "k/h264-a", H264_AU)
    feed(m, "k/h264-b", H264_AU)
    feed(m, "k/h264-c", H264_AU)                         # fourth stream: over the stream cap
    assert sorted(m.streams) == ["k/h264-a", "k/h264-b", "k/h265-a"]
    assert "k/h265-b" in m.rejected and "k/h264-c" in m.rejected
    before = len(FakeStream.made)
    feed(m, "k/h265-b", H265_AU, n=5)
    assert len(FakeStream.made) == before                # not retried inside the minute
    m.sweep(now=100.0 + bridge.REJECT_S + 1)
    assert not m.rejected


def test_quiet_and_ended_streams_are_stopped_and_their_path_is_free_again():
    m = manager()
    feed(m, "k/a", H264_AU)
    feed(m, "k/b", H264_AU)
    a, b = m.streams["k/a"], m.streams["k/b"]
    a.last = 100.0
    b._dead = True
    m.sweep(now=100.0 + bridge.IDLE_S + 1)
    assert not m.streams and a.stopped and b.stopped
    feed(m, "k/a", H264_AU)                              # it comes back: a new stream
    assert "k/a" in m.streams


def test_paths_and_ffmpeg_commands():
    p = bridge.path_for("F2121acad/efdi/air/Cam 1/video")
    assert p.startswith("zenoh-") and p == p.lower() and " " not in p and p != bridge.path_for("F2121acad/efdi/air/Cam 2/video")
    assert bridge.path_for("a/b/c") == bridge.path_for("a/b/c") and len(bridge.path_for("x" * 500)) <= 60
    copy = bridge.ffmpeg_command("h264", "rtmp://127.0.0.1:1935/p")
    assert copy[copy.index("-f") + 1] == "h264" and "copy" in copy and "libx264" not in copy and copy[-1] == "rtmp://127.0.0.1:1935/p"
    hevc = bridge.ffmpeg_command("h265", "rtmp://x/p")
    assert hevc[hevc.index("-f") + 1] == "hevc" and "libx264" in hevc and "copy" not in hevc and "zerolatency" in hevc     # the wall plays WebRTC: H.264 only
    assert bridge.ffmpeg_command("mjpeg", "rtmp://x/p")[bridge.ffmpeg_command("mjpeg", "rtmp://x/p").index("-f") + 1] == "mjpeg"


# ---- drone video as an MPEG transport stream (STANAG 4609)

def ts_message(stream_type, count=4):
    """A program map naming one video stream (and one telemetry stream), then packets of that video."""
    streams = bytes([stream_type, 0xE1, 0x00, 0xF0, 0x00]) + b"\x06\xE1\x01\xF0\x00"
    section = b"\x00\x01\xc1\x00\x00\xe1\x00\xf0\x00" + streams + b"\x00\x00\x00\x00"
    table = b"\x00\x02" + (0xB000 | len(section)).to_bytes(2, "big") + section
    pmt = b"\x47\x50\x00\x10" + table + b"\xff" * (184 - len(table))
    return pmt + (b"\x47\x01\x00\x10" + b"\xaa" * 184) * count + key_frame(stream_type)


def key_frame(stream_type):
    """The packet in which a picture starts that needs no earlier one: its parameter set."""
    start = b"\x00\x00\x01" + (b"\x67\x42\x00\x1e" if stream_type != 0x24 else b"\x42\x01\x01\x01")
    return b"\x47\x41\x00\x10" + start + b"\xaa" * (184 - len(start))


def test_a_transport_stream_is_told_apart_by_its_program_map():
    assert decide([ts_message(0x1B)] * 3) == [None, None, "ts-h264"] and decide([ts_message(0x24)] * 3) == [None, None, "ts-h265"]
    video_only = b"\x47\x01\x00\x10" + b"\xaa" * 184
    assert decide([video_only] * 5 + [ts_message(0x1B)])[-1] == "ts-h264"          # the map comes with a key frame, about once a second
    assert decide([ts_message(0x06)] * vd.TS_GIVE_UP_MESSAGES)[-1] == "reject"      # telemetry without video
    assert decide([ts_message(0x1B), H264_AU])[-1] == "reject"
    assert vd.looks_like_video(ts_message(0x1B)) and not vd.looks_like_video(b"G" + b"x" * 200)


def test_a_transport_stream_goes_to_ffmpeg_as_one_and_h264_is_not_converted():
    copy, convert = bridge.ffmpeg_command("ts-h264", "rtmp://x"), bridge.ffmpeg_command("ts-h265", "rtmp://x")
    for command in (copy, convert):
        assert command[command.index("-f") + 1] == "mpegts" and command[command.index("-map") + 1] == "0:v:0"
        assert "-use_wallclock_as_timestamps" not in command                    # it carries its own times
    assert "copy" in copy and "libx264" in convert


def test_a_stream_joined_in_the_middle_starts_at_a_key_frame_with_the_map_before_it():
    """ffmpeg cannot begin with a picture that needs earlier ones, and it needs the map: seen with a real clip, joined between two key frames."""
    delta = b"\x47\x01\x00\x10" + b"\xaa" * 184
    the_map = ts_message(0x1B)[:188] + delta
    m = manager()
    for data in (delta, the_map, delta, delta, delta):
        m.on_payload("xx/drone/ts", data)
    assert not m.streams
    m.on_payload("xx/drone/ts", key_frame(0x1B))
    (stream,) = m.streams.values()
    assert stream.codec == "ts-h264" and stream.sent == [the_map, key_frame(0x1B)]


def test_copied_streams_do_not_count_as_conversions(monkeypatch):
    monkeypatch.setattr(bridge, "MAX_CONVERT", 1)
    manager = bridge.Manager(start=FakeStream)
    for n in range(3):
        for _ in range(3):
            manager.on_payload(f"xx/drone{n}/ts", ts_message(0x1B))
    assert len(manager.streams) == 3


def test_a_partners_video_is_shown_once_although_the_relay_keeps_a_copy():
    from bridges.vendors.random import relay_bridge
    key, data = "xx/org/drone1/ts", ts_message(0x1B)
    _, copies = relay_bridge.route_payload(key, data, "xx-org")
    assert copies and all(bridge.skipped(copy) for copy, _ in copies) and not bridge.skipped(key)
