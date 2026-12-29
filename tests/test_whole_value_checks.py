"""`$` also matches before a final newline, so a check with match() lets "name\\n" through into a file, a command or a router rule. fullmatch() does not."""
import re
from pathlib import Path

import pytest

COMPOSE = Path(__file__).resolve().parent.parent / "compose"
FILES = [*(COMPOSE / "zenoh-admin" / "api").glob("*.py"), *(COMPOSE / "control").glob("*.py")]


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_a_value_is_checked_to_its_last_character(path):
    text = path.read_text(encoding="utf-8")
    assert re.findall(r"not (_?[A-Z][A-Z_0-9]*)\.match\(", text) == []


def test_a_release_with_a_newline_is_not_followed(tmp_path):
    import json
    import release_follow
    (tmp_path / "zenoh").mkdir()
    wanted = tmp_path / "zenoh" / "release-wanted.json"
    wanted.write_text(json.dumps({"release": "v1.0.0"}))
    assert release_follow.wanted(tmp_path) == "v1.0.0"
    wanted.write_text(json.dumps({"release": "v1.0.0\n"}))
    assert release_follow.wanted(tmp_path) == ""
