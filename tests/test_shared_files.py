"""Shared files must not drift between Core, Edge and Inter; skipped when the sibling repos are not checked out next to this one."""

import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not (ROOT.parent / "EFDI-Edge").is_dir(), reason="sibling repos not checked out")
def test_shared_files_are_identical():
    result = subprocess.run(["bash", str(ROOT / "tools" / "check-shared.sh")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout
