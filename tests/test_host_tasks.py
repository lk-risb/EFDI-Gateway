"""Host jobs from the WebUI: one health check at a time; a certificate token is made without the password touching argv, logs or the answer."""
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "control"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
import host_tasks as ht  # noqa: E402

BODY = {"ca_url": "https://ca1.example:9000", "fingerprint": "ab" * 32, "name": "north-edge", "password": "s3cret pass"}
TOKEN = "eyJhbGciOiJFUzI1NiJ9.payloadpayloadpayload.sig"


def test_health_check_starts_once_and_reports_the_tail_without_colour_codes(tmp_path):
    started = []
    assert ht.health_start(tmp_path, tmp_path, 100.0, lambda argv, **kw: started.append(argv)) == {"ok": True, "started": True}
    assert ht.health_start(tmp_path, tmp_path, 200.0, lambda argv, **kw: started.append(argv))["error"] == "a health check is running"
    assert len(started) == 1 and started[0][-1].endswith("scripts/health.sh")
    (tmp_path / "logs" / "health-check.log").write_text("\x1b[0;32mok\x1b[0m all good\n")
    assert ht.health_status(tmp_path)["output"] == "ok all good\n"


def test_token_password_goes_only_through_a_private_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ht.shutil, "which", lambda name: "/usr/bin/step")
    seen = {}

    def runner(argv, **kw):
        path = kw["env"]["EFDI_STEP_PROVISIONER_PASSWORD_FILE"]
        seen.update(argv=argv, mode=stat.S_IMODE(os.stat(path).st_mode), text=open(path).read(), path=path)
        return subprocess.CompletedProcess(argv, 0, TOKEN + "\n", "")
    out = ht.step_token(tmp_path, BODY, runner)
    assert out == {"ok": True, "name": "north-edge", "token": TOKEN}
    assert seen["mode"] == 0o600 and seen["text"] == "s3cret pass\n" and "s3cret pass" not in " ".join(seen["argv"]) and not os.path.exists(seen["path"])


def test_token_refusals_never_echo_the_password(tmp_path, monkeypatch):
    monkeypatch.setattr(ht.shutil, "which", lambda name: "/usr/bin/step")
    called = []
    for bad in ({**BODY, "ca_url": "http://ca1"}, {**BODY, "fingerprint": "xyz"}, {**BODY, "name": "a b"}, {**BODY, "password": ""}, {**BODY, "password": "a\nb"}):
        assert not ht.step_token(tmp_path, bad, lambda *a, **k: called.append(1))["ok"]
    assert called == []
    out = ht.step_token(tmp_path, BODY, lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "error: wrong s3cret pass given\n"))
    assert not out["ok"] and "s3cret pass" not in out["error"]
    monkeypatch.setattr(ht.shutil, "which", lambda name: None)
    assert "step CLI" in ht.step_token(tmp_path, BODY)["error"]


def test_log_archive_takes_plain_log_files_only_and_respects_the_limit(tmp_path):
    from api import host_ops
    (tmp_path / "a.log").write_text("hello")
    (tmp_path / "secret.pem").write_text("key")
    (tmp_path / "link.log").symlink_to("/etc/passwd")
    name = host_ops.build_log_archive(tmp_path)
    try:
        with tarfile.open(name) as archive:
            assert archive.getnames() == ["efdi-logs/a.log"]
    finally:
        os.unlink(name)
    import pytest
    with pytest.raises(ValueError):
        host_ops.build_log_archive(tmp_path, limit=1)
