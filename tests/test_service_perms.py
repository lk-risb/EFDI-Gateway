"""scripts/service-perms.sh: the service user can read what the admin container (10001) writes, and --check finds what it cannot."""
import getpass
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "service-perms.sh"


def _run(*args, state):
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env={**os.environ, "POD_STATE_DIR": str(state)})


def test_dry_run_groups_and_opens_the_shared_state_only(tmp_path):
    for d in ("zenoh", "integrations/tak", "zenoh-admin/postgres"):
        (tmp_path / d).mkdir(parents=True)
    out = _run("--dry-run", "nobody" if os.geteuid() == 0 else getpass.getuser(), state=tmp_path).stdout      # root as the service user has nothing to group
    assert f"would: chgrp -R 10001 {tmp_path}/zenoh" in out and f"would: chgrp -R 10001 {tmp_path}/integrations" in out
    assert "postgres" not in out                                  # the admin database is never touched


def test_the_console_may_write_its_certificates_and_the_two_prefix_files(tmp_path):
    """install.sh runs as a normal user, who may not give a file to group 10001: the Certificates page then failed with "Permission denied"."""
    (tmp_path / "bundle" / "identity").mkdir(parents=True)
    key = tmp_path / "bundle" / "identity" / "key.pem"
    key.write_text("x")
    for name in ("namespace-prefix", "data-topic-prefix"):
        (tmp_path / name).write_text("xx/unit")
    out = subprocess.run(["bash", str(SCRIPT), "--dry-run", "nobody" if os.geteuid() == 0 else getpass.getuser()], capture_output=True, text=True,
                         env={**os.environ, "POD_STATE_DIR": str(tmp_path), "BUNDLE_DIR": f"{tmp_path}/bundle"}).stdout
    for path in ("bundle/identity", "namespace-prefix", "data-topic-prefix"):
        assert f"would: chgrp 10001 {tmp_path}/{path}\n" in out and f"would: chmod g+rw{'x' if path == 'bundle/identity' else ''} {tmp_path}/{path}\n" in out, out
    assert "key.pem" not in out                                   # the folder only: who may read a private key does not change


def test_the_services_own_their_logs_and_statistics(tmp_path):
    """Docker makes a missing folder it mounts as root: on a first install that was logs and stats, and every native service of a normal user crashed."""
    user = "nobody" if os.geteuid() == 0 else getpass.getuser()
    for name in ("logs", "stats"):
        (tmp_path / name).mkdir()
    out = _run("--dry-run", user, state=tmp_path).stdout
    assert f"would: chown -R {user} {tmp_path}/logs {tmp_path}/stats\n" in out, out


def test_check_lists_a_file_the_service_user_cannot_read(tmp_path):
    if os.geteuid() == 0:
        return                                                    # root reads everything; the check is for the service user
    (tmp_path / "integrations" / "tak").mkdir(parents=True)
    key = tmp_path / "integrations" / "tak" / "key.pem"
    key.write_text("x")
    key.chmod(0)
    out = _run("--check", getpass.getuser(), state=tmp_path)
    assert out.returncode == 1 and "key.pem" in out.stdout
    key.chmod(0o640)
    assert _run("--check", getpass.getuser(), state=tmp_path).returncode == 0
