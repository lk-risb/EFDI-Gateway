"""Backups ordered from the WebUI: the host control agent runs scripts/backup.sh for the operator.

The passphrase is typed in the console, travels admin API -> this agent on loopback (control token), and is handed to backup.sh only through a
mode-0600 file in a private temporary directory (BACKUP_PASSPHRASE_FILE, the script's own unattended path) that is removed as soon as the script
ends. It is never logged, stored, put in a process argument or returned. `create` runs in the foreground (seconds); `restore` stops the pod's
services, so it runs detached and its outcome is in last-restore.json and logs/restore.log. One at a time.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}$")
_lock = threading.Lock()


def backup_dir(state_dir: Path) -> Path:
    return Path(os.environ.get("BACKUP_DIR") or state_dir / "backups" / "app")


def listing(state_dir: Path) -> dict:
    folder = backup_dir(state_dir)
    try:
        files = sorted((p for p in folder.iterdir() if p.is_file() and _NAME.fullmatch(p.name)), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        files = []
    last = {}
    try:
        last = json.loads((state_dir / "last-restore.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"dir": str(folder), "archives": [{"name": p.name, "bytes": p.stat().st_size, "at": int(p.stat().st_mtime)} for p in files[:50]], "last_restore": last}


def _passfile(passphrase: str) -> tuple[str, str]:
    folder = tempfile.mkdtemp(prefix="efdi-backup-")
    path = os.path.join(folder, "pass")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(passphrase + "\n")
    return folder, path


def _check(passphrase) -> str:
    if not isinstance(passphrase, str) or len(passphrase) < 12 or len(passphrase) > 256 or any(c in passphrase for c in "\n\r\0"):
        return "the passphrase must be 12 to 256 characters on one line"
    return ""


def create(root: Path, state_dir: Path, passphrase, runner=subprocess.run) -> dict:
    why = _check(passphrase)
    if why:
        return {"ok": False, "error": why}
    if not _lock.acquire(blocking=False):
        return {"ok": False, "error": "a backup is already running"}
    folder, path = _passfile(passphrase)
    try:
        done = runner([str(root / "scripts" / "backup.sh"), "create"], capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL,
                      env={**os.environ, "BACKUP_PASSPHRASE_FILE": path, "POD_STATE_DIR": str(state_dir)})
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": type(exc).__name__}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        _lock.release()
    tail = (done.stderr or done.stdout or "").strip().splitlines()[-1:] or [""]
    return {"ok": done.returncode == 0, **({} if done.returncode == 0 else {"error": tail[0][:300]}), "archives": listing(state_dir)["archives"][:1]}


def restore(root: Path, state_dir: Path, name, passphrase, popen=subprocess.Popen) -> dict:
    why = _check(passphrase)
    if why:
        return {"ok": False, "error": why}
    if not isinstance(name, str) or not _NAME.fullmatch(name) or not (backup_dir(state_dir) / name).is_file():
        return {"ok": False, "error": "no such archive"}
    folder, path = _passfile(passphrase)
    result, log = state_dir / "last-restore.json", state_dir / "logs" / "restore.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    result.write_text(json.dumps({"state": "running", "archive": name, "at": int(time.time())}), encoding="utf-8")
    script = ('"$@" >"$EFDI_LOG" 2>&1 </dev/null; rc=$?; rm -rf "$EFDI_PASSDIR"; '
              'printf \'{"state": "done", "archive": "%s", "rc": %s, "at": %s}\\n\' "$EFDI_ARCHIVE" "$rc" "$(date +%s)" >"$EFDI_RESULT"')
    popen(["sh", "-c", script, "restore", str(root / "scripts" / "backup.sh"), "restore", str(backup_dir(state_dir) / name)], stdin=subprocess.DEVNULL,
          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
          env={**os.environ, "BACKUP_PASSPHRASE_FILE": path, "BACKUP_YES": "1", "POD_STATE_DIR": str(state_dir), "EFDI_LOG": str(log),
               "EFDI_RESULT": str(result), "EFDI_ARCHIVE": name, "EFDI_PASSDIR": folder})
    return {"ok": True, "started": name}
