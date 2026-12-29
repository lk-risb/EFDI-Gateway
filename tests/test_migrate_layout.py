"""scripts/migrate-layout.sh: old directory names move to the current ones, safely and repeatably."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/migrate-layout.sh"


def _run(env_file, *args):
    return subprocess.run([str(SCRIPT), *args], env={"EFDI_ENV_FILE": str(env_file), "PATH": "/usr/bin:/bin"},
                          capture_output=True, text=True, check=True).stdout


def _host(tmp_path):
    bundle = tmp_path / "certs"
    (bundle / "local").mkdir(parents=True)
    (bundle / "local" / "efdi-ca-root.pem").write_text("ca")
    env = tmp_path / ".env"
    env.write_text(f"BUNDLE_DIR={bundle}\nEFDI_CERT_DIR={bundle}/local\nOTHER=1\n")
    return bundle, env


def test_dry_run_changes_nothing(tmp_path):
    bundle, env = _host(tmp_path)
    out = _run(env)
    assert "dry run" in out
    assert (bundle / "local").is_dir() and not (bundle / "local").is_symlink() and not (bundle / "identity").exists()
    assert "identity" not in env.read_text()


def test_execute_moves_keeps_link_and_env_copy(tmp_path):
    bundle, env = _host(tmp_path)
    _run(env, "--execute")
    assert (bundle / "identity" / "efdi-ca-root.pem").read_text() == "ca"
    assert (bundle / "local").is_symlink() and (bundle / "local" / "efdi-ca-root.pem").exists()
    assert f"EFDI_CERT_DIR={bundle}/identity\n" in env.read_text() and "OTHER=1" in env.read_text()
    assert f"{bundle}/local" in (tmp_path / ".env.bak-layout").read_text()


def test_execute_twice_is_a_no_op(tmp_path):
    bundle, env = _host(tmp_path)
    _run(env, "--execute")
    assert "already current" in _run(env, "--execute")


def test_both_directories_present_is_left_alone(tmp_path):
    bundle, env = _host(tmp_path)
    (bundle / "identity").mkdir()
    out = _run(env, "--execute")
    assert "CONFLICT" in out and (bundle / "local").is_dir() and not (bundle / "local").is_symlink()


def test_state_directory_moves_with_env_and_a_link(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    script = root / "scripts" / "migrate-layout.sh"
    script.write_text(SCRIPT.read_text())
    script.chmod(0o755)
    (root / ".test-pod-state" / "logs").mkdir(parents=True)
    (root / ".test-pod-state" / "logs" / "a.log").write_text("x")
    env = tmp_path / ".env"
    env.write_text(f"POD_STATE_DIR={root}/.test-pod-state\nOTHER=1\n")
    run = lambda *a: subprocess.run([str(script), *a], env={"EFDI_ENV_FILE": str(env), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True).stdout  # noqa: E731
    assert "dry run" in run() and (root / ".test-pod-state").is_dir() and not (root / ".test-pod-state").is_symlink()
    run("--execute")
    assert (root / "state" / "logs" / "a.log").read_text() == "x"
    assert (root / ".test-pod-state").is_symlink() and (root / ".test-pod-state" / "logs" / "a.log").exists()
    assert os.readlink(root / ".test-pod-state") == "state"   # relative: the checkout can move (gateway, 2026-12-09)
    assert f"POD_STATE_DIR={root}/state\n" in env.read_text() and "OTHER=1" in env.read_text()
    assert "already current" in run("--execute")


def test_a_state_directory_elsewhere_is_left_alone(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    script = root / "scripts" / "migrate-layout.sh"
    script.write_text(SCRIPT.read_text())
    script.chmod(0o755)
    (root / ".test-pod-state").mkdir()
    env = tmp_path / ".env"
    env.write_text("POD_STATE_DIR=/srv/efdi-state\n")
    out = subprocess.run([str(script), "--execute"], env={"EFDI_ENV_FILE": str(env), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, check=True).stdout
    assert "already current" in out and (root / ".test-pod-state").is_dir() and not (root / ".test-pod-state").is_symlink()


def _key_host(tmp_path):
    bundle = tmp_path / "certs"
    (bundle / "identity").mkdir(parents=True)
    (bundle / "identity" / "efdi-ca-root-key.pem").write_text("key")
    env = tmp_path / ".env"
    env.write_text(f"BUNDLE_DIR={bundle}\n")
    return bundle, env, bundle / "identity" / "efdi-ca-root-key.pem", bundle / "ca" / "efdi-ca-root-key.pem"


def test_ca_key_leaves_the_mounted_identity_folder(tmp_path):
    _, env, old, new = _key_host(tmp_path)
    assert "dry run" in _run(env) and old.is_file() and not new.exists()
    _run(env, "--execute")
    assert new.read_text() == "key" and not old.exists() and not old.is_symlink()
    assert (new.stat().st_mode & 0o777) == 0o600 and (new.parent.stat().st_mode & 0o777) == 0o700
    assert "already current" in _run(env, "--execute")


def test_ca_key_also_moves_from_the_old_folder_name(tmp_path):
    bundle, env = _host(tmp_path)
    (bundle / "local" / "efdi-ca-root-key.pem").write_text("key")
    assert "efdi-ca-root-key.pem" in _run(env)
    _run(env, "--execute")
    assert (bundle / "ca" / "efdi-ca-root-key.pem").read_text() == "key" and not (bundle / "identity" / "efdi-ca-root-key.pem").exists()


def test_a_different_ca_key_is_never_overwritten(tmp_path):
    _, env, old, new = _key_host(tmp_path)
    new.parent.mkdir()
    new.write_text("other")
    assert "CONFLICT" in _run(env, "--execute") and new.read_text() == "other" and old.read_text() == "key"
    new.write_text("key")                       # the same key twice: the copy in the mounted folder goes
    _run(env, "--execute")
    assert not old.exists() and new.read_text() == "key"


def test_an_empty_old_folder_docker_made_is_replaced_by_the_link(tmp_path):
    bundle, env = _host(tmp_path)
    (bundle / "local" / "efdi-ca-root.pem").unlink()
    (bundle / "identity").mkdir()
    _run(env, "--execute")
    assert (bundle / "local").is_symlink()
