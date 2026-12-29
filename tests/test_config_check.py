"""Config check: parsing like start.sh, rules by key name, no false alarm on empty values or trailing comments."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "control"))
import config_check as cc  # noqa: E402


def test_parse_handles_quotes_comments_and_empty():
    v = cc.parse("A=1   # note\nB='x y'\nC=\nD=  # only a comment\n# E=5\nbad line\n")
    assert v == {"A": "1", "B": "x y", "C": "", "D": ""}


def test_rules_by_key_name():
    bad = cc.check({"TAK_PORT": "70000", "CAT48_RADAR_LAT": "95", "CAT48_RADAR_LON": "x", "NFFI_LAYER_RECONNECT_S": "-1", "DISK_PCT": "101",
                    "TAK_TLS": "yes", "NFFI_LAYER_BIND": "not-an-ip", "ZENOH_FABRIC_ENDPOINTS": "[1,", "NTFY_URL": "ftp://x"})
    assert len(bad) == 9
    assert not cc.check({"TAK_PORT": "8089", "CAT48_RADAR_LAT": "54.7", "NFFI_LAYER_RECONNECT_S": "10", "NTFY_DISK_PCT": "85", "TAK_TLS": "1",
                         "NFFI_LAYER_BIND": "127.0.0.1", "ZENOH_FABRIC_ENDPOINTS": '["tls/a:7447"]', "NTFY_URL": "https://ntfy.example.org", "OTHER": "anything", "TAK_PORT_X": ""})


def test_secrets_are_not_echoed():
    assert "hunter2" not in " ".join(cc.check({"NTFY_TOKEN_PORT": "hunter2"}))


def test_admin_secret_key_must_be_long_enough_and_is_not_echoed():
    short = "abc123"
    out = " ".join(cc.check({"ZENOH_ADMIN_SECRET_KEY": short}))
    assert "ZENOH_ADMIN_SECRET_KEY" in out and short not in out
    assert cc.check({"ZENOH_ADMIN_SECRET_KEY": "a" * 64}) == []
    assert cc.check({"ZENOH_ADMIN_SECRET_KEY": ""}) == []          # empty is the installer's job (it generates one)
