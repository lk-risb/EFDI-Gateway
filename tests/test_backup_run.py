"""Backups ordered from the WebUI: the passphrase reaches backup.sh only through a private 0600 file that is gone afterwards."""
import os
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "control"))
import backup_run as br  # noqa: E402

PASS = "correct horse battery"


def test_create_hands_the_passphrase_over_in_a_private_file_and_removes_it(tmp_path):
    seen = {}

    def runner(argv, **kw):
        path = kw["env"]["BACKUP_PASSPHRASE_FILE"]
        seen.update(argv=argv, mode=stat.S_IMODE(os.stat(path).st_mode), text=open(path).read(), path=path)
        assert PASS not in " ".join(argv)
        return subprocess.CompletedProcess(argv, 0, "ok\n", "")
    out = br.create(tmp_path, tmp_path, PASS, runner)
    assert out["ok"] and seen["mode"] == 0o600 and seen["text"] == PASS + "\n" and seen["argv"][-1] == "create"
    assert not os.path.exists(seen["path"]) and PASS not in str(out)


def test_a_short_or_multiline_passphrase_never_reaches_the_script(tmp_path):
    called = []
    for bad in ("short", "x" * 300, "twelve chars\nand more", None):
        assert not br.create(tmp_path, tmp_path, bad, lambda *a, **k: called.append(1))["ok"]
    assert called == []


def test_a_failing_script_is_reported_without_the_passphrase(tmp_path):
    out = br.create(tmp_path, tmp_path, PASS, lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "backup.sh: disk full\n"))
    assert not out["ok"] and out["error"] == "backup.sh: disk full" and PASS not in str(out)


def test_listing_and_restore_only_of_an_archive_in_the_backup_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    folder = tmp_path / "backups" / "app"
    folder.mkdir(parents=True)
    (folder / "efdi-20261111.tar.enc").write_bytes(b"x" * 10)
    assert br.listing(tmp_path)["archives"][0]["name"] == "efdi-20261111.tar.enc"
    started = []
    for bad in ("../../etc/passwd", "missing.enc", "", None):
        assert not br.restore(tmp_path, tmp_path, bad, PASS, lambda *a, **k: started.append(a))["ok"]
    assert started == []
    out = br.restore(tmp_path, tmp_path, "efdi-20261111.tar.enc", PASS, lambda argv, **kw: started.append((argv, kw["env"])))
    argv, env = started[0]
    assert out == {"ok": True, "started": "efdi-20261111.tar.enc"} and argv[-2] == "restore" and env["BACKUP_YES"] == "1" and PASS not in " ".join(argv)


def test_backup_archive_never_holds_the_radar_sites_file(tmp_path):
    """Runs the real scripts/backup.sh on a throwaway state dir: sites.json stays out, visibility.json and other integrations go in."""
    import shutil
    root = Path(__file__).resolve().parents[1]
    if not shutil.which("openssl"):
        raise AssertionError("openssl is needed for this test")
    state = tmp_path / "state"
    (state / "integrations" / "radar").mkdir(parents=True)
    (state / "integrations" / "radar" / "sites.json").write_text('{"1-2": [54.1, 24.2]}')
    (state / "integrations" / "radar" / "visibility.json").write_text('{"visible": []}')
    (state / "integrations" / "other.json").write_text("{}")
    pw = tmp_path / "pw"
    pw.write_text(PASS + "\n")
    pw.chmod(0o600)
    out = tmp_path / "out"
    env = {**os.environ, "POD_STATE_DIR": str(state), "BACKUP_DIR": str(out), "BACKUP_PASSPHRASE_FILE": str(pw)}
    repo = tmp_path / "repo"          # a copy of the script in its own tree, so it reads no real compose/.env (no database)
    (repo / "scripts").mkdir(parents=True)
    (repo / "compose").mkdir()
    shutil.copy(root / "scripts" / "backup.sh", repo / "scripts" / "backup.sh")
    run = subprocess.run(["bash", str(repo / "scripts" / "backup.sh"), "create"], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    archive = next(out.glob("efdi-backup-*.tar.gz.enc"))
    dec = subprocess.run(f"openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass file:{pw} -in {archive} | tar -tzf -",
                         shell=True, capture_output=True, text=True)
    assert dec.returncode == 0, dec.stderr
    names = dec.stdout
    assert "integrations/radar/visibility.json" in names and "integrations/other.json" in names
    assert "sites.json" not in names
