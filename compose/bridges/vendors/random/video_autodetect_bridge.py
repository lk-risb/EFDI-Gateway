#!/usr/bin/env python3
"""video_autodetect_bridge.py — any key on this router that carries video appears on the video wall.

Subscribes to everything on the local Zenoh router (federated data arrives under `raw/ingest/**`, so it is covered too),
recognises video from the payloads (protocols/vendors/random/video_detect.py: H.264 and H.265 Annex B, Motion JPEG, MPEG transport streams) and pushes each stream into mediamtx over RTMP
under `zenoh-<name>`; the video wall already shows every mediamtx path, so the page needs no change. A stream stops when its key has been quiet for
`VIDEO_AUTODETECT_IDLE_S` (its path then leaves the wall by itself).

  H.264   copied as it is (ffmpeg -c copy)
  H.265   converted to H.264 (libx264, ultrafast, zerolatency): browsers cannot reliably play H.265 over WebRTC (mediamtx's own documentation: Chrome only on
          Windows with a capable GPU), and the wall plays through WebRTC. It costs CPU, so the number of conversions is capped.
  MJPEG   converted to H.264 the same way.
  MPEG-TS a transport stream (STANAG 4609, what drones send) is one of the above inside: copied when it holds H.264, converted when it holds H.265.

This is the generic route. A publisher that uses GStreamer's zenohsink on one agreed key can still use video_zenoh_bridge.py.

Safety: at most `VIDEO_AUTODETECT_MAX` streams (10) and `VIDEO_AUTODETECT_MAX_CONVERT` conversions (6); a message over 8 MiB and a key above 20 MB/s are dropped; a key
that fits nothing, or that is over the caps, is not looked at again for a minute. Keys that carry admin space (`@`), control (`ctl`) or reports (`_meta`) are skipped.
Frames are never stored: they go from the router to ffmpeg's pipe and nowhere else.

Config (compose/.env):
  VIDEO_AUTODETECT_MAX=10  VIDEO_AUTODETECT_MAX_CONVERT=6  VIDEO_AUTODETECT_IDLE_S=30
  VIDEO_AUTODETECT_FFMPEG=ffmpeg  VIDEO_AUTODETECT_RTMP_HOST=127.0.0.1  VIDEO_AUTODETECT_RTMP_PORT=1935  VIDEO_AUTODETECT_PATH_PREFIX=zenoh-
"""

from __future__ import annotations

import hashlib
import os
import queue
import re
import subprocess
import threading
import time

from ecs_log import get_logger
from protocols.vendors.random import edge_roots
from protocols.vendors.random.edge_commands import T2_NAME
from protocols.vendors.random.gateway import open_session, payload_bytes, subscribe
from protocols.vendors.random.video_detect import Detector, looks_like_video

log = get_logger("video-autodetect")

MAX_STREAMS = int(os.environ.get("VIDEO_AUTODETECT_MAX", "10"))
MAX_CONVERT = int(os.environ.get("VIDEO_AUTODETECT_MAX_CONVERT", "6"))
IDLE_S = float(os.environ.get("VIDEO_AUTODETECT_IDLE_S", "30"))
FFMPEG = os.environ.get("VIDEO_AUTODETECT_FFMPEG", "ffmpeg")
RTMP_HOST = os.environ.get("VIDEO_AUTODETECT_RTMP_HOST", "127.0.0.1")
RTMP_PORT = os.environ.get("VIDEO_AUTODETECT_RTMP_PORT", "1935")
PATH_PREFIX = os.environ.get("VIDEO_AUTODETECT_PATH_PREFIX", "zenoh-")
MAX_MESSAGE = 8 * 1024 * 1024
MAX_BYTES_PER_S = 20_000_000
REJECT_S = 60.0
QUEUE_MAX = 200
COPIED = ("h264", "ts-h264")                  # the wall plays these as they are; the others cost a conversion each
_SKIP_SEGMENTS = ("ctl", "_meta")
_BEHIND_T2 = re.compile(rf"^(?:.*?/)?{T2_NAME}/[^/]+-edge(?=/)")      # the root of a router behind a T2


def skipped(key: str) -> bool:
    parts = key.split("/")
    if any(p.startswith("@") or p in _SKIP_SEGMENTS for p in parts):
        return True
    behind = _BEHIND_T2.match(key)
    if behind and behind.group(0) not in edge_roots.latest():       # nobody approved that router yet: its video stays off the wall
        return True
    return any(a.startswith("peer-") and b == "raw" for a, b in zip(parts, parts[1:]))      # the relay's copy: the partner's own key is on this router too


def path_for(key: str) -> str:
    """A mediamtx path for a key: the last three segments, lower case and plain, plus a short hash of the whole key so two keys never share a path."""
    tail = "-".join(key.split("/")[-3:]).lower()
    tail = re.sub(r"[^a-z0-9._-]+", "-", tail).strip("-.")[:40] or "video"
    return "{}{}-{}".format(PATH_PREFIX, tail, hashlib.sha1(key.encode()).hexdigest()[:6])


def ffmpeg_command(codec: str, url: str, binary: str = "ffmpeg") -> list[str]:
    """ffmpeg reading raw frames on stdin and publishing to `url` (RTMP). H.264 is copied, everything else becomes H.264."""
    ts = codec.startswith("ts-")
    source = "mpegts" if ts else {"h264": "h264", "h265": "hevc", "mjpeg": "mjpeg"}[codec]
    head = [binary, "-hide_banner", "-loglevel", "error", "-fflags", "+genpts", "-flags", "low_delay", "-probesize", "200000", "-analyzeduration", "500000",
            *([] if ts else ["-use_wallclock_as_timestamps", "1"]), "-f", source, "-i", "pipe:0", *(["-map", "0:v:0"] if ts else []), "-an"]
    video = ["-c:v", "copy"] if codec in COPIED else ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-g", "50"]
    return head + video + ["-f", "flv", url]


class Stream:
    def __init__(self, key: str, codec: str) -> None:
        self.key, self.codec, self.path = key, codec, path_for(key)
        self.url = "rtmp://{}:{}/{}".format(RTMP_HOST, RTMP_PORT, self.path)
        self.proc = subprocess.Popen(ffmpeg_command(codec, self.url, FFMPEG), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.queue: queue.Queue = queue.Queue(maxsize=QUEUE_MAX)
        self.last = time.monotonic()
        self.window_start, self.window_bytes = time.monotonic(), 0
        self.alive = True
        threading.Thread(target=self._write, name="video-" + self.path, daemon=True).start()

    def push(self, data: bytes) -> None:
        now = time.monotonic()
        self.last = now
        if now - self.window_start >= 1:
            self.window_start, self.window_bytes = now, 0
        self.window_bytes += len(data)
        if self.window_bytes > MAX_BYTES_PER_S:
            return
        try:
            self.queue.put_nowait(data)
        except queue.Full:
            try:
                self.queue.get_nowait()          # the live picture matters more than the old frame
                self.queue.put_nowait(data)
            except (queue.Empty, queue.Full):
                pass

    def _write(self) -> None:
        while self.alive and self.proc.poll() is None:
            try:
                data = self.queue.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                break
        self.alive = False

    def dead(self) -> bool:
        return not self.alive or self.proc.poll() is not None

    def stop(self) -> None:
        self.alive = False
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except (subprocess.TimeoutExpired, OSError):
            self.proc.kill()


class Manager:
    def __init__(self, start=Stream) -> None:
        self.start = start
        self.lock = threading.Lock()
        self.streams: dict[str, Stream] = {}
        self.detectors: dict[str, Detector] = {}
        self.rejected: dict[str, float] = {}

    def on_payload(self, key: str, data: bytes, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if len(data) < 5 or len(data) > MAX_MESSAGE or skipped(key):
            return
        with self.lock:
            stream = self.streams.get(key)
            if stream is not None:
                stream.push(data)
                return
            if self.rejected.get(key, 0) > now or not looks_like_video(data):
                return
            detector = self.detectors.setdefault(key, Detector())
            verdict = detector.feed(data)
            if verdict is None:
                return
            del self.detectors[key]
            if verdict == "reject":
                self.rejected[key] = now + REJECT_S
                return
            converts = sum(1 for s in self.streams.values() if s.codec not in COPIED)
            if len(self.streams) >= MAX_STREAMS or (verdict not in COPIED and converts >= MAX_CONVERT):
                self.rejected[key] = now + REJECT_S
                log.warning("not started (cap): {} {}".format(verdict, key))
                return
            try:
                self.streams[key] = self.start(key, verdict)
            except OSError as exc:
                self.rejected[key] = now + REJECT_S
                log.error("ffmpeg did not start: {}".format(exc))
                return
            if detector.head not in (None, data):
                self.streams[key].push(detector.head)
            self.streams[key].push(data)
            log.info("video found: {} {} -> {}".format(verdict, key, self.streams[key].path))

    def sweep(self, now: float | None = None) -> None:
        """Stop streams that went quiet or whose ffmpeg ended; forget old rejections and half-made detectors."""
        now = time.monotonic() if now is None else now
        with self.lock:
            for key, stream in list(self.streams.items()):
                if stream.dead() or now - stream.last > IDLE_S:
                    log.info("video stopped: {} ({})".format(stream.path, "ended" if stream.dead() else "quiet"))
                    stream.stop()
                    del self.streams[key]
            for key in [k for k, until in self.rejected.items() if until <= now]:
                del self.rejected[key]
            if len(self.detectors) > 2000:
                self.detectors.clear()

    def stop_all(self) -> None:
        with self.lock:
            for stream in self.streams.values():
                stream.stop()
            self.streams.clear()


def main() -> None:
    manager = Manager()
    while True:
        try:
            session = open_session()
            break
        except Exception as exc:  # noqa: BLE001
            log.error("local Zenoh connect failed: {} — retry in 10s".format(exc))
            time.sleep(10)
    subscribe(session, "**", lambda sample: manager.on_payload(str(sample.key_expr), payload_bytes(sample)))
    log.info("watching the local router for video (max {} streams, {} conversions, idle {} s)".format(MAX_STREAMS, MAX_CONVERT, IDLE_S))
    try:
        while True:
            time.sleep(5)
            manager.sweep()
    except KeyboardInterrupt:
        pass
    finally:
        manager.stop_all()
        session.close()


if __name__ == "__main__":
    main()
