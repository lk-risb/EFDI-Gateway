"""Pending edge routers on the gateway map (api/topology.py pending_edges): listed or registered, never heard."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api.topology import pending_edges  # noqa: E402

EDGE = "XX/UNIT/SITE-A-EDGE"


def test_listed_router_nobody_heard_is_pending():
    cards = pending_edges([EDGE], [], set(), set())
    assert [(c["namespace"], c["pending"], c["layer"], c["online"]) for c in cards] == [(EDGE, "listed", "edge", False)]


def test_registry_state_wins_and_registry_only_rows_show():
    registry = [{"name": "site-a-edge", "state": "in_transit", "note": "courier"}, {"name": "x-edge", "state": "issued", "note": ""}]
    cards = {c["namespace"]: c for c in pending_edges([EDGE], registry, set(), set())}
    assert cards[EDGE]["pending"] == "in_transit" and cards[EDGE]["pending_note"] == "courier"
    assert cards["x-edge"]["pending"] == "issued"


def test_heard_enrolled_or_revoked_routers_are_not_pending():
    registry = [{"name": "site-a-edge", "state": "enrolled", "note": ""}, {"name": "gone-edge", "state": "revoked", "note": ""}]
    assert pending_edges([EDGE], registry, {EDGE}, set()) == []            # answered a status poll
    assert pending_edges([EDGE], [], set(), {EDGE}) == []                  # already on the map
    assert pending_edges(["XX/UNIT/gone-edge"], registry, set(), set()) == []   # revoked is final


def _names_file(tmp_path, monkeypatch, text):
    from api import topology
    path = tmp_path / "device-names.json"
    path.write_text(text)
    monkeypatch.setattr(topology, "DEVICE_NAMES_PATH", path)
    monkeypatch.setitem(topology._PEER_NAMES, "at", __import__("time").monotonic())
    monkeypatch.setitem(topology._PEER_NAMES, "names", {"100.64.10.1": "netbird-name", "100.64.10.7": "site-b"})
    return topology


def test_a_router_dialled_by_its_lan_address_is_named_from_the_device_list(tmp_path, monkeypatch):
    topology = _names_file(tmp_path, monkeypatch, '{"192.0.2.65": "swarm4", "100.64.10.1": "listed-name"}')
    neighbors = [{"router_zid": zid, "whatami": "router", "address": (address, 7447)}
                 for zid, address in (("aa", "192.0.2.65"), ("bb", "100.64.10.1"), ("cc", "100.64.10.7"), ("dd", "192.0.2.99"))]
    monkeypatch.setattr(topology, "_link_traffic", dict)
    topology._remember_hosts(neighbors, {("192.0.2.65", 7447)})
    hosts = {zid: info.get("host") for zid, info in topology._LOCAL_HOSTS.items()}
    topology._LOCAL_HOSTS.clear()
    assert hosts == {"aa": "swarm4", "bb": "listed-name", "cc": "site-b", "dd": None}      # the list first, then NetBird, else the raw ID


def test_a_missing_or_broken_device_list_leaves_the_netbird_names(tmp_path, monkeypatch):
    for text in ("not json", "[1, 2]", '{"192.0.2.65": 5, "192.0.2.66": ""}'):
        topology = _names_file(tmp_path, monkeypatch, text)
        assert topology._device_names() == {"100.64.10.1": "netbird-name", "100.64.10.7": "site-b"}
    topology.DEVICE_NAMES_PATH.unlink()
    assert topology._device_names() == {"100.64.10.1": "netbird-name", "100.64.10.7": "site-b"}
