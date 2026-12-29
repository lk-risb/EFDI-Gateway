"""scripts/health.sh looks at a running gateway. The checks of the code itself (tests, linters, the console build) are tools/check.sh: on a gateway
they installed Node.js and pytest, and a finding of theirs made a healthy gateway "failed"."""
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _code(path: str) -> str:
    return "\n".join(line for line in (ROOT / path).read_text().splitlines() if not line.lstrip().startswith("#"))


def test_health_installs_no_developer_tools_and_runs_no_code_checks():
    assert not re.search(r"pytest|pnpm|\bnpm\b|nodejs|shellcheck|gitleaks|type-check|git .*diff --check", _code("scripts/health.sh"))


def test_health_installs_python_packages_only_from_the_lock():
    installs = re.findall(r"pip install[^\n]*(?:\\\n[^\n]*)*", _code("scripts/health.sh"))
    assert installs and all("PIP_DEP_ARGS" in line for line in installs)


def test_the_code_checks_are_all_in_one_script():
    text = _code("tools/check.sh")
    assert os.access(ROOT / "tools" / "check.sh", os.X_OK)
    for check in ("pytest", "shellcheck", "gitleaks", "type-check", "lint", "diff --check"):
        assert check in text, check
    assert "sudo" not in text and "compose/venv" not in text


def _check_with(tmp_path, **env):
    """tools/check.sh in a copy whose only content is the script: no check can pass there, so only how it picks its Python is seen."""
    (tmp_path / "tools").mkdir(parents=True)
    script = tmp_path / "tools" / "check.sh"
    script.write_text((ROOT / "tools" / "check.sh").read_text())
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    fake = tmp_path / "compose" / "zenoh-admin" / ".venv" / "bin" / "python"
    fake.parent.mkdir(parents=True)
    fake.write_text("#!/bin/sh\necho \"repo python $*\"\n")
    fake.chmod(0o755)
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), **env})


def test_the_code_checks_use_the_repositorys_own_python(tmp_path):
    assert "repo python -m pytest" in _check_with(tmp_path).stdout


def test_a_python_without_our_packages_is_said_at_once_with_the_command_that_helps(tmp_path):
    bare = tmp_path / "bare"
    bare.write_text("#!/bin/sh\nexit 1\n")
    bare.chmod(0o755)
    done = _check_with(tmp_path / "repo", PYTHON=str(bare))
    assert done.returncode == 1 and "requirements.lock" in done.stderr and "== " not in done.stdout
