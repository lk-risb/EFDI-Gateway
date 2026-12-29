"""scripts/install-logrotate.sh: the service logs must stay bounded (2026-12-07: 2.3 GB, one log 1.6 GB)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install-logrotate.sh"


def _sections(env: dict) -> dict:
    out = subprocess.run([str(SCRIPT), "--print"], env=env, capture_output=True, text=True, check=True).stdout
    parts, name = {}, None
    for line in out.splitlines(keepends=True):
        if line.startswith("### "):
            name = Path(line[4:].strip()).name
            parts[name] = ""
        else:
            parts[name] += line
    return parts


def _env(tmp_path, **extra) -> dict:
    return dict(os.environ, POD_STATE_DIR=str(tmp_path / "state"), EFDI_SYSTEMD_DIR=str(tmp_path / "systemd"),
                EFDI_LOGROTATE_CONF=str(tmp_path / "efdi-logrotate.conf"), **extra)


def test_config_cuts_at_50_mb_keeps_7_and_truncates_in_place(tmp_path):
    conf = _sections(_env(tmp_path))["efdi-logrotate.conf"]
    assert f"{tmp_path}/state/logs/*.log {{" in conf
    for word in ("maxsize 50M", "rotate 7", "compress", "copytruncate", "missingok", "notifempty", "daily"):
        assert f"    {word}\n" in conf, word
    assert "delaycompress" not in conf  # an uncompressed .1 would add 50 MB per log


def test_timer_is_hourly_and_runs_only_our_file(tmp_path):
    parts = _sections(_env(tmp_path))
    assert "OnCalendar=hourly" in parts["efdi-logrotate.timer"]
    assert "WantedBy=timers.target" in parts["efdi-logrotate.timer"]
    assert f"--state /var/lib/logrotate/efdi.status {tmp_path}/efdi-logrotate.conf" in parts["efdi-logrotate.service"]


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="systemd-analyze is not installed")
def test_units_pass_systemd_analyze(tmp_path):
    parts = _sections(_env(tmp_path, EFDI_LOGROTATE_BIN="/bin/true"))
    for name in ("efdi-logrotate.service", "efdi-logrotate.timer"):
        (tmp_path / name).write_text(parts[name])
    result = subprocess.run(["systemd-analyze", "verify", str(tmp_path / "efdi-logrotate.timer")],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def _stubs(tmp_path, logrotate_rc: int) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/calls\n')
    (bin_dir / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
    (bin_dir / "logrotate").write_text(f"#!/bin/sh\nexit {logrotate_rc}\n")
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    (tmp_path / "systemd").mkdir()
    return bin_dir


def test_install_writes_checks_and_enables_the_timer(tmp_path):
    bin_dir = _stubs(tmp_path, 0)
    env = _env(tmp_path, PATH=f"{bin_dir}:{os.environ['PATH']}", EFDI_LOGROTATE_BIN=str(bin_dir / "logrotate"))
    subprocess.run([str(SCRIPT)], env=env, capture_output=True, text=True, check=True)
    parts = _sections(env)
    assert (tmp_path / "efdi-logrotate.conf").read_text() == parts["efdi-logrotate.conf"]
    assert (tmp_path / "systemd" / "efdi-logrotate.timer").read_text() == parts["efdi-logrotate.timer"]
    assert (tmp_path / "calls").read_text().splitlines() == ["daemon-reload", "enable --now efdi-logrotate.timer"]


def test_a_config_logrotate_rejects_is_never_installed(tmp_path):
    bin_dir = _stubs(tmp_path, 1)
    env = _env(tmp_path, PATH=f"{bin_dir}:{os.environ['PATH']}", EFDI_LOGROTATE_BIN=str(bin_dir / "logrotate"))
    result = subprocess.run([str(SCRIPT)], env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert not (tmp_path / "efdi-logrotate.conf").exists()
    assert not (tmp_path / "calls").exists()


def test_install_and_update_install_it():
    for name in ("install.sh", "update.sh"):
        text = (ROOT / "scripts" / name).read_text()
        assert "scripts/install-logrotate.sh\" || warn" in text, name


def test_every_container_caps_its_log():
    """Docker's json logs filled the VPS /var on 2026-12-08; every gateway container carries the cap itself."""
    compose = yaml.safe_load((ROOT / "compose" / "docker-compose.yml").read_text())
    for name, service in compose["services"].items():
        assert service.get("logging", {}).get("options") == {"max-size": "50m", "max-file": "3"}, name


def test_the_database_health_check_names_the_database():
    """Without a name it asks for one called like the user: a FATAL line in the database log every ten seconds."""
    database = yaml.safe_load((ROOT / "compose" / "docker-compose.yml").read_text())["services"]["zenoh-admin-db"]
    name = next(line.split("=", 1)[1] for line in database["environment"] if line.startswith("POSTGRES_DB="))
    assert " -d {}".format(name) in database["healthcheck"]["test"][1]


def test_a_clean_debian_gets_logrotate_first(tmp_path):
    """Debian 13 has none: two gateways ran without any limit on their logs."""
    bin_dir = _stubs(tmp_path, 0)
    program = bin_dir / "logrotate"
    program.rename(tmp_path / "package")
    (bin_dir / "apt-get").write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/apt\n[ "$1" != install ] || cp {tmp_path}/package {program}\n')
    (bin_dir / "apt-get").chmod(0o755)
    env = _env(tmp_path, PATH=f"{bin_dir}:{os.environ['PATH']}", EFDI_LOGROTATE_BIN=str(program))
    result = subprocess.run([str(SCRIPT)], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "install -y -qq logrotate" in (tmp_path / "apt").read_text()
    assert (tmp_path / "efdi-logrotate.conf").is_file()
