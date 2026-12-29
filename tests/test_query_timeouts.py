"""Every Zenoh query says how long it waits: a querier that sets none gets Zenoh's 10 s default and a slow
answer is cut off."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "compose"


def test_every_session_get_names_a_timeout():
    offenders = []
    for path in ROOT.rglob("*.py"):
        if any(part in {".venv", "venv", "node_modules", "state"} for part in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "import zenoh" not in text:
            continue
        for match in re.finditer(r"\b(?:_?session|sess)\.get\(", text):
            call = text[match.start(): text.find(")\n", match.start()) + 2] if "\n" in text[match.start():match.start() + 400] else ""
            if "timeout" not in call:
                offenders.append("{}:{}".format(path.relative_to(ROOT), text.count("\n", 0, match.start()) + 1))
    assert not offenders, offenders
