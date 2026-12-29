#!/usr/bin/env python3
"""video_klv_bridge.py — the KLV (MISB ST 0601) of every video-wall stream that carries one, kept as "latest values" for the console.

A STANAG 4609 source (SRT/RTSP, MPEG-TS) sends camera position, look direction and time as KLV next to the video. mediamtx passes it on as a KLV track
(browsers get the video only). This service finds the paths that have one (mediamtx API, loopback), reads the KLV with ffmpeg (`-map 0:d:0 -c copy -f data`),
decodes it (protocols/vendors/random/klv_st0601.py) and writes the newest packet to `${POD_STATE_DIR}/video-klv/<path>.json`. The host control agent
serves those files (`GET /v1/klv`), the admin API relays them to signed-in users (`GET /api/streams/klv`), and the video tile shows them.

Nothing is stored beyond the newest packet; a file older than `VIDEO_KLV_FRESH_S` is not served. The files are mode 0600 because a sensor position is in them.

Config (compose/.env): VIDEO_KLV_MAX=10  VIDEO_KLV_FFMPEG=ffmpeg  VIDEO_KLV_RTSP_PORT=8554  VIDEO_KLV_API=http://127.0.0.1:9997  VIDEO_KLV_FRESH_S=10
"""

from __future__ import annotations

import json
import base64
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from ecs_log import get_logger
from protocols.vendors.random import klv_st0601

log = get_logger("video-klv")

MAX_PATHS = int(os.environ.get("VIDEO_KLV_MAX", "10"))
FFMPEG = os.environ.get("VIDEO_KLV_FFMPEG", "ffmpeg")
RTSP_PORT = os.environ.get("VIDEO_KLV_RTSP_PORT", "8554")
API = os.environ.get("VIDEO_KLV_API", "http://127.0.0.1:9997").rstrip("/")
STATE = Path(os.environ.get("POD_STATE_DIR", Path(__file__).resolve().parents[4] / "compose" / "state")) / "video-klv"
WRITE_EVERY_S = 0.5
POLL_S = 3.0
SAFE = re.compile(r"[^A-Za-z0-9._-]")


def file_for(path: str) -> Path:
    return STATE / (SAFE.sub("_", path)[:100] + ".json")


def klv_paths() -> list[str]:
    """Names of the ready mediamtx paths that have a KLV track."""
    token = base64.b64encode("efdi-api:{}".format(os.environ.get("MEDIAMTX_API_PASS", "")).encode()).decode()   # the API refuses anyone else
    request = urllib.request.Request(API + "/v3/paths/list?itemsPerPage=200", headers={"Authorization": "Basic " + token})
    with urllib.request.urlopen(request, timeout=5) as response:
        items = json.load(response).get("items", [])
    return [i["name"] for i in items if i.get("ready") and "KLV" in (i.get("tracks") or []) and isinstance(i.get("name"), str)]


def write_latest(path: str, decoded: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    target = file_for(path)
    tmp = target.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump({"path": path, "at": time.time(), **decoded}, handle)
    os.replace(tmp, target)


def read_stream(path: str, active: set[str]) -> None:
    """One ffmpeg per path, restarted while the path still carries KLV."""
    url = "rtsp://127.0.0.1:%s/%s" % (RTSP_PORT, urllib.parse.quote(path))
    while path in active:
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url, "-map", "0:d:0", "-c", "copy", "-f", "data", "-"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        buf, last_write = b"", 0.0
        try:
            while path in active:
                chunk = proc.stdout.read(4096)
                if not chunk:
                    break
                packets, buf = klv_st0601.split_packets(buf + chunk)
                if packets and time.time() - last_write >= WRITE_EVERY_S:
                    write_latest(path, klv_st0601.decode(packets[-1]))
                    last_write = time.time()
        finally:
            proc.kill()
            proc.wait()
        if path in active:
            time.sleep(2)


def main() -> None:
    active: set[str] = set()
    log.info("video-klv: watching %s for paths with a KLV track", API)
    while True:
        try:
            wanted = set(klv_paths()[:MAX_PATHS])
        except (OSError, ValueError) as exc:
            log.warning("mediamtx API not readable: %s", exc)
            wanted = set()
        for path in wanted - active:
            active.add(path)
            threading.Thread(target=read_stream, args=(path, active), daemon=True).start()
            log.info("reading KLV of %s", path)
        for path in active - wanted:
            active.discard(path)
            file_for(path).unlink(missing_ok=True)
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
