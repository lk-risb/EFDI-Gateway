"""Scheduled Trivy scan of what this pod runs: the running container images and the repo's pinned dependencies.

Report only. It never stops or blocks anything: containment is a separate, explicit step. The result is one JSON file in the
pod state dir; the admin API reads it through the control agent. Trivy needs its vulnerability database, so it needs outbound
internet or a local mirror (TRIVY_SKIP_DB_UPDATE=true and TRIVY_CACHE_DIR are honoured, as trivy reads them itself).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

SEVERITIES = ("CRITICAL", "HIGH")
MAX_FINDINGS = 500
SCAN_TIMEOUT_S = 900
INTERVAL_S = 24 * 3600
_SKIP_DIRS = "node_modules,.venv,dist,compose/state,compose/certs"

_lock = threading.Lock()
_running = False


def _result_file(state_dir: Path) -> Path:
    return state_dir / "vuln" / "last.json"


def _images() -> list[str]:
    try:
        out = subprocess.run(["docker", "ps", "--format", "{{.Image}}"], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted({line.strip() for line in out.stdout.splitlines() if line.strip()})


def _trivy(args: list[str]) -> list[dict]:
    """Findings of one trivy run; raises RuntimeError with trivy's last error line."""
    proc = subprocess.run(
        ["trivy", *args, "--quiet", "--format", "json", "--scanners", "vuln", "--severity", ",".join(SEVERITIES)],
        capture_output=True, text=True, timeout=SCAN_TIMEOUT_S, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr.strip().splitlines() or ["trivy failed"])[-1][:300])
    found = []
    for result in json.loads(proc.stdout or "{}").get("Results") or []:
        for vuln in result.get("Vulnerabilities") or []:
            found.append({
                "id": vuln.get("VulnerabilityID", ""),
                "severity": vuln.get("Severity", ""),
                "package": vuln.get("PkgName", ""),
                "installed": vuln.get("InstalledVersion", ""),
                "fixed": vuln.get("FixedVersion", ""),
                "file": result.get("Target", ""),
                "title": (vuln.get("Title") or "")[:160],
            })
    return found


def _scan(root: Path, state_dir: Path) -> None:
    global _running
    started = time.time()
    report: dict = {"scanned_at": started, "trivy": None, "error": None, "targets": [], "findings": []}
    try:
        version = subprocess.run(["trivy", "--version"], capture_output=True, text=True, timeout=20, check=False)
        report["trivy"] = (version.stdout.splitlines() or [""])[0].replace("Version:", "").strip() or None
        targets = [("image", name, ["image", name]) for name in _images()]
        targets.append(("repo", root.name, ["fs", "--skip-dirs", _SKIP_DIRS, str(root)]))
        for kind, name, args in targets:
            entry = {"kind": kind, "name": name, "critical": 0, "high": 0, "error": None}
            try:
                for item in _trivy(args):
                    item["target"] = name
                    report["findings"].append(item)
                    entry["critical" if item["severity"] == "CRITICAL" else "high"] += 1
            except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
                entry["error"] = str(exc)[:300]
            report["targets"].append(entry)
    except OSError as exc:
        report["error"] = f"trivy could not be run: {exc}"
    report["findings"].sort(key=lambda f: (f["severity"] != "CRITICAL", f["target"], f["id"]))
    report["findings"] = report["findings"][:MAX_FINDINGS]
    path = _result_file(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report), encoding="utf-8")
    tmp.replace(path)
    with _lock:
        _running = False


def status(state_dir: Path) -> dict:
    try:
        report = json.loads(_result_file(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {"scanned_at": None, "trivy": None, "error": None, "targets": [], "findings": []}
    report["available"] = shutil.which("trivy") is not None
    report["running"] = _running
    return report


def start(root: Path, state_dir: Path) -> bool:
    """Begin a scan in the background; False when trivy is missing or a scan is already running."""
    global _running
    if shutil.which("trivy") is None:
        return False
    with _lock:
        if _running:
            return False
        _running = True
    threading.Thread(target=_scan, args=(root, state_dir), daemon=True).start()
    return True


def schedule(root: Path, state_dir: Path, stop: threading.Event) -> None:
    """Daily scan: first one shortly after start-up when the last report is missing or older than a day."""
    def loop() -> None:
        while not stop.wait(300 if status(state_dir)["scanned_at"] is None else 3600):
            last = status(state_dir)["scanned_at"]
            if last is None or time.time() - last > INTERVAL_S:
                start(root, state_dir)
    threading.Thread(target=loop, daemon=True).start()
