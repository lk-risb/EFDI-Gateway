import asyncio
import os
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose"))

from api import release_rules as api  # noqa: E402
from protocols.vendors.random import release_rules  # noqa: E402


class _Db:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        pass


@pytest.fixture
def pod(monkeypatch, tmp_path):
    """The console and the layers see one directory, as the compose bind mount makes them."""
    monkeypatch.setattr(api, "_DIR", tmp_path)
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path / "pod"))
    (tmp_path / "pod" / "integrations").mkdir(parents=True)
    (tmp_path / "pod" / "integrations" / "release").symlink_to(tmp_path)
    release_rules._cache = (0.0, 0.0, [])
    return tmp_path


def _put(rules, db=None):
    return asyncio.run(api.set_rules(api.Rules(rules=[api.Rule(**r) for r in rules]), db or _Db(), SimpleNamespace(id="u1")))


def _refresh():
    release_rules._cache = (0.0, 0.0, [])


def test_a_source_with_no_rule_goes_everywhere_as_before(pod):
    for c2 in release_rules.C2_SYSTEMS:
        assert release_rules.allowed({"_src": "ingest:json:lt"}, c2) and release_rules.allowed({}, c2)


@pytest.mark.parametrize("order", [1, -1])
def test_when_the_key_and_the_data_name_two_sides_the_stricter_rule_holds(pod, order):
    _put([{"source": "x", "affiliation": "friendly", "to": ["tak"]}, {"source": "x", "affiliation": "hostile", "to": []}][::order])
    _refresh()
    assert not release_rules.allowed({"_src": "x", "affiliation": "friendly", "_side": "hostile"}, "tak")
    assert release_rules.allowed({"_src": "x", "affiliation": "friendly", "_side": "friendly"}, "tak")


def test_a_longer_source_still_wins_over_a_stricter_short_one(pod):
    _put([{"source": "x", "to": []}, {"source": "x:y", "to": ["tak"]}])
    _refresh()
    assert release_rules.allowed({"_src": "x:y"}, "tak") and not release_rules.allowed({"_src": "x:z"}, "tak")


def test_the_console_limits_a_source_and_the_layers_obey(pod):
    db = _Db()
    _put([{"source": "ingest:json:lt", "to": ["tak"]}], db)
    _refresh()
    track = {"_src": "ingest:json:lt:camera7"}                                      # a prefix match
    assert release_rules.allowed(track, "tak")
    assert not release_rules.allowed(track, "sitaware")
    assert release_rules.allowed({"_src": "ingest:json:pl"}, "sitaware")           # another source: untouched
    assert db.added[-1].action == "release_rules" and "ingest:json:lt -> tak" in db.added[-1].detail


def test_the_longest_source_wins_and_an_empty_list_holds_a_source_back(pod):
    _put([{"source": "ingest:", "to": ["tak", "sitaware"]}, {"source": "ingest:json:lt", "to": []}])
    _refresh()
    assert release_rules.allowed({"_src": "ingest:geojson:x"}, "tak")
    assert not any(release_rules.allowed({"_src": "ingest:json:lt"}, c2) for c2 in release_rules.C2_SYSTEMS)


def test_removing_a_rule_restores_the_default_and_is_audited(pod):
    db = _Db()
    _put([{"source": "ingest:json:lt", "to": []}], db)
    _put([], db)
    _refresh()
    assert release_rules.allowed({"_src": "ingest:json:lt"}, "tak") and db.added[-1].detail == "ingest:json:lt removed"
    assert asyncio.run(api.list_rules())["rules"] == []


def test_bad_input_is_refused(pod):
    with pytest.raises(ValidationError):
        api.Rule(source="has space", to=[])
    with pytest.raises(ValidationError):
        api.Rule(source="ok", to=["nowhere"])
    with pytest.raises(ValidationError):
        api.Rules(rules=[api.Rule(source="a", to=[]), api.Rule(source="a", to=["tak"])])


def test_a_missing_directory_is_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "_DIR", tmp_path / "missing")
    with pytest.raises(HTTPException) as err:
        _put([])
    assert err.value.status_code == 500 and "update.sh" in err.value.detail


def test_a_rule_for_one_affiliation_beats_the_whole_source_rule(pod):
    _put([{"source": "ingest:json:lt", "to": ["tak", "sitaware"]}, {"source": "ingest:json:lt", "affiliation": "hostile", "to": ["tak"]}])
    _refresh()
    assert release_rules.allowed({"_src": "ingest:json:lt", "affiliation": "Hostile"}, "tak")
    assert not release_rules.allowed({"_src": "ingest:json:lt", "affiliation": "hostile"}, "sitaware")
    assert release_rules.allowed({"_src": "ingest:json:lt", "affiliation": "friendly"}, "sitaware")
    with pytest.raises(ValidationError):
        api.Rule(source="a", affiliation="pirate", to=[])
