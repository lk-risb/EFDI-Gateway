"""allowed_signers: validated, written for the host and sent in every intent; release-wanted: only once the canaries confirmed."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")

from api import release_signers as rs  # noqa: E402

KEY = "AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
LINE = f'me@x namespaces="git" ssh-ed25519 {KEY}'


def test_a_real_allowed_signers_line_passes_and_comments_are_dropped():
    assert rs.clean_signers(f"# release manager\n{LINE}\n\n") == LINE + "\n"
    assert rs.clean_signers(LINE + " comment") .endswith("comment\n")


@pytest.mark.parametrize("bad", ["", "# only a comment", "me@x ssh-ed25519 " + KEY, f'me@x namespaces="git" ssh-ed25519 short', f'me x namespaces="git" ssh-ed25519 {KEY}',
                                 f'me@x namespaces="git" ssh-dss {KEY}', "\n".join([LINE] * 21)])
def test_anything_else_is_refused(bad):
    with pytest.raises(ValueError):
        rs.clean_signers(bad)


def test_wanted_names_the_release_only_after_the_canaries_confirmed(tmp_path):
    path = tmp_path / "wanted.json"
    for state, expect in (("rolling", ""), ("halted", ""), ("none", ""), ("open", "v1"), ("complete", "v1")):
        rs.write_wanted("v1", state, path)
        assert json.loads(path.read_text())["release"] == expect, state
    rs.write_wanted(None, "open", path)
    assert json.loads(path.read_text())["release"] == ""


def test_missing_signers_file_reads_as_empty(tmp_path):
    assert rs.read_signers(tmp_path / "none") == ""
