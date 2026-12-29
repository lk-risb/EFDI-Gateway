"""The gateway follows the release the operator declared in the fleet intent, by itself, in a maintenance window.

`release-wanted.json` (written by the admin API next to the router config, see zenoh-admin/api/release_signers.py) names a tag only once the canary
routers confirmed it; this host agent compares it with `git describe`, and when they differ and the local time is inside GATEWAY_UPDATE_WINDOW
(default 02:00-05:00; `always` for any time) it runs `scripts/update.sh --to <tag> --yes` detached, because the update restarts this agent too.
update.sh checks the tag's signature against allowed_signers, so an unsigned or wrongly signed tag is refused on the machine, not here.

A tag whose update failed is never tried again (the operator picks another tag or fixes the cause); an update still running is not started twice.
The outcome is in `last-gateway-update.json` and `GET /v1/release-follow`. A second gateway runs the same code: each follows the same intent.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import release_watch

CHECK_S = 600
RUNNING_MAX_S = 3600
WINDOW = os.environ.get("GATEWAY_UPDATE_WINDOW", "02:00-05:00")
_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}$")
_WINDOW = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def wanted(state_dir: Path) -> str:
    tag = _read(state_dir / "zenoh" / "release-wanted.json").get("release")
    return tag if isinstance(tag, str) and _TAG.fullmatch(tag) and not tag.startswith("-") else ""


def in_window(now: time.struct_time, window: str = WINDOW) -> bool:
    """True inside HH:MM-HH:MM local time (may wrap midnight) or when the window is `always`. A malformed window is never open: no update by accident."""
    if window.strip().lower() == "always":
        return True
    match = _WINDOW.match(window.strip())
    if not match:
        return False
    start, end = int(match[1]) * 60 + int(match[2]), int(match[3]) * 60 + int(match[4])
    minute = now.tm_hour * 60 + now.tm_min
    return start <= minute < end if start <= end else (minute >= start or minute < end)


def decide(tag: str, current: str, last: dict, now: float, window_open: bool) -> str:
    """'' = start now, otherwise the reason not to."""
    if not tag:
        return "no release declared or the canaries have not confirmed it"
    if tag == current:
        return "already on it"
    if last.get("state") == "running" and now - float(last.get("at", 0)) < RUNNING_MAX_S:
        return "an update is running"
    if last.get("to") == tag and last.get("state") == "done" and last.get("rc") not in (0, None):
        return "this tag failed here; not tried again"
    if not window_open:
        return "outside the maintenance window"
    return ""


def current_version(root: Path) -> str:
    try:
        return subprocess.run(["git", "describe", "--tags", "--always"], cwd=root, capture_output=True, text=True, timeout=10,
                              stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def start(root: Path, state_dir: Path, tag: str, flags: list[str] | None = None) -> None:
    """Run update.sh detached. `flags` default to `--to <tag>`; `tag` is also the label kept in the result file."""
    result = state_dir / "last-gateway-update.json"
    log = state_dir / "logs" / "gateway-update.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    result.write_text(json.dumps({"state": "running", "to": tag, "at": int(time.time())}), encoding="utf-8")
    script = ('"$@" >"$EFDI_UPD_LOG" 2>&1 </dev/null; rc=$?; '
              'printf \'{"state": "done", "to": "%s", "rc": %s, "at": %s}\\n\' "$EFDI_UPD_TO" "$rc" "$(date +%s)" >"$EFDI_UPD_RESULT"')
    subprocess.Popen(["sh", "-c", script, "update", str(root / "scripts" / "update.sh"), *(flags or ["--to", tag]), "--yes"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                     env={**os.environ, "EFDI_NONINTERACTIVE": "1", "GIT_TERMINAL_PROMPT": "0", "EFDI_UPD_LOG": str(log), "EFDI_UPD_RESULT": str(result),
                          "EFDI_UPD_TO": tag})


ACTIONS = {"rollback": (["--rollback"], "rollback"), "os": (["--os-only"], "os-patch")}


def request(root: Path, state_dir: Path, action: str, now: float | None = None, starter=None) -> dict:
    """An operator's order from the WebUI: `now` (move to the declared release outside the window), `rollback` (the previous version) or `os`
    (patch the host OS only). One at a time; `now` still needs a declared, canary-confirmed release and a tag that has not failed here."""
    now = time.time() if now is None else now
    last = _read(state_dir / "last-gateway-update.json")
    if last.get("state") == "running" and now - float(last.get("at", 0)) < RUNNING_MAX_S:
        return {"ok": False, "error": "an update is running"}
    starter = starter or start
    if action == "now":
        tag = wanted(state_dir)
        why = decide(tag, current_version(root), last, now, True)
        if why:
            return {"ok": False, "error": why}
        starter(root, state_dir, tag)
        return {"ok": True, "started": tag}
    if action in ACTIONS:
        flags, label = ACTIONS[action]
        starter(root, state_dir, label, flags)
        return {"ok": True, "started": label}
    return {"ok": False, "error": "unknown action"}


def status(root: Path, state_dir: Path) -> dict:
    tag, last = wanted(state_dir), _read(state_dir / "last-gateway-update.json")
    current = current_version(root)
    return {"wanted": tag, "current": current, "window": WINDOW, "window_open": in_window(time.localtime()), "last": last,
            "news": release_watch.news(state_dir), "waiting": decide(tag, current, last, time.time(), in_window(time.localtime())) or "starting"}


def schedule(root: Path, state_dir: Path, stop: threading.Event, log=print, settings=dict) -> None:
    """`settings()`: the settings file as it is now, so a change in the console needs no restart."""
    def loop() -> None:
        looked, asked = float("-inf"), None
        while not stop.wait(CHECK_S):
            try:
                sources = settings().get("RELEASE_SOURCES", "")
                if sources != asked or time.monotonic() - looked >= release_watch.CHECK_S:
                    looked, asked = time.monotonic(), sources
                    release_watch.check(root, state_dir, sources)
                tag, last = wanted(state_dir), _read(state_dir / "last-gateway-update.json")
                if tag and not decide(tag, current_version(root), last, time.time(), in_window(time.localtime())):
                    log("release-follow: updating to {}".format(tag))
                    start(root, state_dir, tag)
            except Exception as exc:  # noqa: BLE001 - the loop must survive anything; the next round tries again
                log("release-follow: {} ({})".format(type(exc).__name__, str(exc)[:120]))
    threading.Thread(target=loop, daemon=True, name="release-follow").start()
