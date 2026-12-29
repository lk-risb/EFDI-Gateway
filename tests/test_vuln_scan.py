"""Trivy scan report kept by the control agent: parsing, counting, failures, and a single scan at a time."""

import json
import pathlib
import subprocess
import sys
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "control"))

import vuln_scan  # noqa: E402


def _trivy_json(*vulns):
    return json.dumps({"Results": [{"Target": "requirements.txt", "Vulnerabilities": list(vulns)}]})


def _vuln(vuln_id, severity, package="pkg"):
    return {"VulnerabilityID": vuln_id, "Severity": severity, "PkgName": package, "InstalledVersion": "1.0", "FixedVersion": "1.1", "Title": "t"}


def _fake_run(outputs):
    def run(cmd, **_):
        if cmd[:2] == ["docker", "ps"]:
            return subprocess.CompletedProcess(cmd, 0, "img:1\n", "")
        if cmd[:2] == ["trivy", "--version"]:
            return subprocess.CompletedProcess(cmd, 0, "Version: 0.70.0\n", "")
        key = cmd[1]  # "image" or "fs"
        out = outputs[key]
        if isinstance(out, Exception):
            return subprocess.CompletedProcess(cmd, 1, "", "FATAL\nDB download failed")
        return subprocess.CompletedProcess(cmd, 0, out, "")
    return run


def test_scan_counts_sorts_and_writes_report(tmp_path):
    outputs = {"image": _trivy_json(_vuln("CVE-2", "HIGH"), _vuln("CVE-1", "CRITICAL")), "fs": _trivy_json(_vuln("CVE-3", "HIGH"))}
    with patch("vuln_scan.subprocess.run", side_effect=_fake_run(outputs)):
        vuln_scan._running = True
        vuln_scan._scan(tmp_path, tmp_path)
    report = json.loads((tmp_path / "vuln" / "last.json").read_text())
    assert report["trivy"] == "0.70.0"
    assert [f["id"] for f in report["findings"]] == ["CVE-1", "CVE-2", "CVE-3"]  # critical first, then by target
    image = next(t for t in report["targets"] if t["kind"] == "image")
    assert (image["critical"], image["high"]) == (1, 1)
    assert vuln_scan._running is False


def test_one_failing_target_is_reported_and_the_rest_still_scan(tmp_path):
    outputs = {"image": RuntimeError("x"), "fs": _trivy_json(_vuln("CVE-3", "HIGH"))}
    with patch("vuln_scan.subprocess.run", side_effect=_fake_run(outputs)):
        vuln_scan._scan(tmp_path, tmp_path)
    report = json.loads((tmp_path / "vuln" / "last.json").read_text())
    assert next(t for t in report["targets"] if t["kind"] == "image")["error"] == "DB download failed"
    assert [f["id"] for f in report["findings"]] == ["CVE-3"]


def test_status_without_a_report_and_without_trivy(tmp_path):
    with patch("vuln_scan.shutil.which", return_value=None):
        status = vuln_scan.status(tmp_path)
        assert status["scanned_at"] is None and status["available"] is False
        assert vuln_scan.start(tmp_path, tmp_path) is False


def test_second_scan_is_refused_while_one_runs(tmp_path):
    with patch("vuln_scan.shutil.which", return_value="/usr/bin/trivy"), patch("vuln_scan.threading.Thread"):
        vuln_scan._running = False
        assert vuln_scan.start(tmp_path, tmp_path) is True
        assert vuln_scan.start(tmp_path, tmp_path) is False
    vuln_scan._running = False
