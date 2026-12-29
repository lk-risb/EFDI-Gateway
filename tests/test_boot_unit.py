"""scripts/install-boot-unit.sh: the native services must come back after a reboot (2026-11-19: they did not)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install-boot-unit.sh"


def _print_unit() -> str:
    return subprocess.run([str(SCRIPT), "--print"], capture_output=True, text=True, check=True).stdout


def test_unit_runs_restore_at_boot_after_docker_and_netbird():
    unit = _print_unit()
    assert f"ExecStart={ROOT}/scripts/start.sh --restore" in unit
    assert f"ExecStop={ROOT}/scripts/stop.sh native" in unit
    assert "Environment=EFDI_NONINTERACTIVE=1" in unit
    assert "Type=oneshot" in unit and "RemainAfterExit=yes" in unit
    assert "After=network-online.target docker.service netbird.service" in unit
    assert "WantedBy=multi-user.target" in unit


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="systemd-analyze is not installed")
def test_unit_passes_systemd_analyze(tmp_path):
    unit = tmp_path / "efdi-start.service"
    unit.write_text(_print_unit())
    result = subprocess.run(["systemd-analyze", "verify", str(unit)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_install_writes_enables_and_never_starts(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    (bin_dir / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> {calls}\n')
    (bin_dir / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    unit_dir = tmp_path / "systemd"
    unit_dir.mkdir()
    env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", EFDI_SYSTEMD_DIR=str(unit_dir))
    subprocess.run([str(SCRIPT)], env=env, capture_output=True, text=True, check=True)
    assert (unit_dir / "efdi-start.service").read_text() == _print_unit()
    lines = calls.read_text().splitlines()
    assert lines == ["daemon-reload", "enable efdi-start.service"]


def test_install_and_update_install_the_unit():
    for name in ("install.sh", "update.sh"):
        text = (ROOT / "scripts" / name).read_text()
        start = text.index('scripts/start.sh" --restore\nok "')
        assert "install-boot-unit.sh" in text[start:start + 400], name


def test_unit_names_the_real_folder_when_run_through_a_symlink(tmp_path):
    # gateway4, 2026-12-10: update.sh was run through the old path (a symlink to /gateway), so the boot unit and every restarted
    # service named the old path, and the next stop did not recognise them. The scripts resolve their folder with pwd -P.
    link = tmp_path / "old-install"
    link.symlink_to(ROOT)
    unit = subprocess.run([str(link / "scripts/install-boot-unit.sh"), "--print"], capture_output=True, text=True,
                          check=True).stdout
    assert f"ExecStart={ROOT}/scripts/start.sh --restore" in unit and str(link) not in unit
