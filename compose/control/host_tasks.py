"""Host jobs the operator orders from the WebUI: the health check and a one-time certificate token.

health   runs scripts/health.sh detached (it can take minutes and restarts things it heals); the outcome is in last-health.json and
         logs/health-check.log, whose tail the console shows. One at a time.
token    runs scripts/pki/new-token.sh for one name. The provisioner password is typed by its holder in the console for this one run, reaches the
         script only through a private mode-0600 file (EFDI_STEP_PROVISIONER_PASSWORD_FILE) that is removed when the script ends, and is never
         stored, logged or returned. The answer is the token: valid for minutes, usable once, good for that name only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

RUNNING_MAX_S = 3600
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FINGERPRINT = re.compile(r"^[0-9a-fA-F:]{64,95}$")
_PROVISIONER = re.compile(r"^[A-Za-z0-9._@-]{1,128}$")
_URL = re.compile(r"^https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$")
_SANS = re.compile(r"^[A-Za-z0-9._:,-]{0,600}$")


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def health_status(state_dir: Path) -> dict:
    try:
        with open(state_dir / "logs" / "health-check.log", "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 12000))
            tail = handle.read().decode("utf-8", "replace")
    except OSError:
        tail = ""
    return {"last": _read(state_dir / "last-health.json"), "output": re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", tail)}


def health_start(root: Path, state_dir: Path, now: float | None = None, popen=subprocess.Popen) -> dict:
    now = time.time() if now is None else now
    result, log = state_dir / "last-health.json", state_dir / "logs" / "health-check.log"
    last = _read(result)
    if last.get("state") == "running" and now - float(last.get("at", 0)) < RUNNING_MAX_S:
        return {"ok": False, "error": "a health check is running"}
    log.parent.mkdir(parents=True, exist_ok=True)
    result.write_text(json.dumps({"state": "running", "at": int(now)}), encoding="utf-8")
    script = '"$@" >"$EFDI_LOG" 2>&1 </dev/null; rc=$?; printf \'{"state": "done", "rc": %s, "at": %s}\\n\' "$rc" "$(date +%s)" >"$EFDI_RESULT"'
    popen(["sh", "-c", script, "health", str(root / "scripts" / "health.sh")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL, start_new_session=True,
          env={**os.environ, "EFDI_NONINTERACTIVE": "1", "TERM": "dumb", "EFDI_LOG": str(log), "EFDI_RESULT": str(result)})
    return {"ok": True, "started": True}


def step_token(root: Path, body: dict, runner=subprocess.run) -> dict:
    url, fingerprint, name = str(body.get("ca_url") or os.environ.get("EFDI_STEP_CA_URL") or "").rstrip("/"), str(body.get("fingerprint") or ""), str(body.get("name") or "")
    provisioner, sans, password = str(body.get("provisioner") or ""), str(body.get("sans") or ""), body.get("password")
    if not _URL.fullmatch(url) or not _FINGERPRINT.fullmatch(fingerprint) or not _NAME.fullmatch(name) or (provisioner and not _PROVISIONER.fullmatch(provisioner)) or not _SANS.fullmatch(sans):
        return {"ok": False, "error": "need an https CA URL, the root fingerprint (64 hex digits), a name, and optionally a provisioner and extra names"}
    if not isinstance(password, str) or not 1 <= len(password) <= 512 or any(c in password for c in "\n\r\0"):
        return {"ok": False, "error": "type the provisioner password (one line)"}
    if shutil.which("step") is None:
        return {"ok": False, "error": "the step CLI is not installed on this gateway host"}
    folder = tempfile.mkdtemp(prefix="efdi-step-")
    path = os.path.join(folder, "pass")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(password + "\n")
        argv = [str(root / "scripts" / "pki" / "new-token.sh"), url, fingerprint, name] + ([provisioner] if provisioner else [])
        done = runner(argv, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                      env={**os.environ, "EFDI_STEP_PROVISIONER_PASSWORD_FILE": path, "EFDI_STEP_EXTRA_SANS": sans})
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": type(exc).__name__}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    token = (done.stdout or "").strip().splitlines()[-1:] or [""]
    if done.returncode != 0 or not re.fullmatch(r"[A-Za-z0-9_.-]{20,8192}", token[0]):
        reason = ((done.stderr or "").strip().splitlines()[-1:] or ["the token was not made"])[0]
        return {"ok": False, "error": reason.replace(password, "***")[:300]}
    return {"ok": True, "name": name, "token": token[0]}
