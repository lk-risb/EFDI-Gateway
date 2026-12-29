"""c2_preflight.sh: a C2 connection that should run and does not is a fault; one that is not set up is not."""
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "c2_preflight.sh"


def preflight(tmp_path, supervisor: str, state=True) -> tuple[int, str]:
    """`supervisor`: what the stand-in for `supervisor.py --check` does."""
    (tmp_path / "tests").mkdir()
    shutil.copy(SCRIPT, tmp_path / "tests")
    python = tmp_path / "compose/venv/bin/python3"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_text(f"#!/bin/bash\n{supervisor}\n")
    python.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin:/usr/sbin"} | ({"POD_STATE_DIR": str(tmp_path)} if state else {})
    done = subprocess.run(["bash", str(tmp_path / "tests/c2_preflight.sh")], capture_output=True, text=True, timeout=30, env=env)
    return done.returncode, done.stdout


def test_a_gateway_without_a_c2_system_is_healthy(tmp_path):
    code, text = preflight(tmp_path, "exit 0")
    assert code == 0 and "DOWN" not in text and text.count("not set up") == 3


def test_a_connection_that_should_run_is_down(tmp_path):
    code, text = preflight(tmp_path, 'echo "tak_layer: crashed"; exit 1')
    assert code == 1 and text.count("DOWN") == 1 and text.count("not set up") == 2


@pytest.mark.parametrize("broken", ["echo Traceback >&2; exit 1", "exit 127"])
def test_down_when_nobody_can_say_what_should_run(tmp_path, broken):
    code, text = preflight(tmp_path, broken)
    assert code == 1 and text.count("DOWN") == 3


def test_the_question_is_about_this_gateways_own_state_folder(tmp_path):
    """The supervisor reads POD_STATE_DIR from its environment; here it stands only in compose/.env."""
    (tmp_path / "compose").mkdir()
    (tmp_path / "compose/.env").write_text("POD_STATE_DIR=/srv/state\n")
    code, text = preflight(tmp_path, '[ "$POD_STATE_DIR" = /srv/state ] || exit 1', state=False)
    assert code == 0, text
