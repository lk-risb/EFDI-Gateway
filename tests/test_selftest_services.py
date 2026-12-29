"""The self-test after an update waits for the services and fails when one that should run stays down (scripts/_selftest.sh)."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(tmp_path, answers):
    """`answers`: what the supervisor's check prints, one per try; the last one stays."""
    for number, text in enumerate(answers):
        (tmp_path / f"answer-{number}").write_text(text)
    python = tmp_path / "python"
    python.write_text(f'''#!/bin/bash
[ "$*" = "{ROOT}/compose/control/supervisor.py --check" ] && [ "$POD_STATE_DIR" = /pod/state ] || {{ echo "called with $*"; exit 1; }}
n=$(cat "{tmp_path}/tries" 2>/dev/null || echo 0); echo $((n + 1)) >"{tmp_path}/tries"
[ "$n" -lt {len(answers)} ] || n={len(answers) - 1}
cat "{tmp_path}/answer-$n"; [ ! -s "{tmp_path}/answer-$n" ]
''')
    python.chmod(0o755)
    (tmp_path / ".env").write_text("POD_STATE_DIR=/pod/state\n")
    script = f'''unset POD_STATE_DIR; ENV_FILE="{tmp_path}/.env"; ROOT="{ROOT}"; PYTHON="{python}"; warn() {{ echo "warn: $*"; }}; sleep() {{ :; }}
. "{ROOT}/scripts/_selftest.sh"; efdi_services_up'''
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=5)
    return done.returncode, done.stdout, int((tmp_path / "tries").read_text())


def test_a_service_that_stays_down_fails_and_is_named(tmp_path):
    code, out, tries = run(tmp_path, ["asterix: degraded (asterix-cat48-raw)\n"])
    assert code != 0 and "asterix: degraded (asterix-cat48-raw)" in out and tries > 10


def test_a_service_that_is_still_starting_is_waited_for(tmp_path):
    assert run(tmp_path, ["mqtt: stopped\n", "mqtt: stopped\n", ""]) == (0, "", 3)


def test_the_check_of_an_unknown_state_folder_is_no_success(tmp_path):
    """Without the folder's name the agent looks in its default one, finds nothing selected there and would call that healthy."""
    (tmp_path / ".env").write_text("OTHER=1\n")
    script = f'''unset POD_STATE_DIR; ENV_FILE="{tmp_path}/.env"; ROOT="{ROOT}"; PYTHON=true; warn() {{ :; }}; . "{ROOT}/scripts/_selftest.sh"; efdi_services_up'''
    assert subprocess.run(["bash", "-c", script], capture_output=True, timeout=5).returncode != 0


def test_the_self_test_uses_it():
    assert "efdi_services_up || failed=1" in (ROOT / "scripts" / "_selftest.sh").read_text()
