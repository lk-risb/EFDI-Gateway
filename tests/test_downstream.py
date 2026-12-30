import asyncio
import json
import os
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))

from api import downstream  # noqa: E402


def _sample(report):
    return SimpleNamespace(payload=json.dumps(report).encode())


def _report(zid, nbytes):
    return {"router_zid": zid, "port": 50000, "streams": [{"label": "cot", "source": "10.0.0.5", "datagrams": 3, "bytes": nbytes}]}


def test_edge_streams_validated_and_rated(monkeypatch):
    downstream._STREAMS.clear()
    downstream.handle_streams_sample(_sample(_report("ab12", 100)))
    downstream._STREAMS["ab12"]["at"] -= 10
    downstream.handle_streams_sample(_sample(_report("ab12", 600)))
    got = downstream.edge_streams("ab12")
    assert got["active"] and got["port"] == 50000
    assert round(got["streams"][0]["bytes_per_s"]) == 50


def test_edge_streams_rejects_forged_fields():
    downstream._STREAMS.clear()
    downstream.handle_streams_sample(_sample({"router_zid": "../x", "streams": []}))
    downstream.handle_streams_sample(_sample({"router_zid": "ab12", "streams": [{"label": "evil", "source": "10.0.0.5"}, {"label": "cot", "source": "not-an-ip"}]}))
    assert downstream.edge_streams("ab12")["streams"] == []
    assert downstream.edge_streams("../x") is None


def test_c2_nodes_sum_push_pull(monkeypatch):
    downstream._C2_RATE.clear()
    monkeypatch.setattr(downstream, "_control", lambda path: {"targets": [{"kind": "tak", "host": "tak.example.org", "services": [{"name": "tak_layer", "direction": "push", "running": True}]}]})
    monkeypatch.setattr(downstream, "_read_snapshots", lambda: {
        "egress-c2-tak-push-tak_layer": {"frames_out": 4, "bytes_out": 400},
        "egress-c2-tak-push-tak_alert_layer": {"frames_out": 1, "bytes_out": 50},
        "c2-tak-pull-tak_bridge": {"frames_in": 2, "bytes_in": 20},
    })
    (node,) = downstream.c2_nodes()
    assert node["layer"] == "c2" and node["host"] == "tak.example.org" and node["online"]
    assert node["c2"]["push"]["bytes"] == 450 and node["c2"]["pull"]["frames"] == 2


def test_every_listed_edge_is_listened_to_once_and_again_on_a_new_session():
    asked = []
    session, known = SimpleNamespace(declare_subscriber=lambda key, handler: asked.append(key)), set()
    downstream.listen_to(session, ["xx/a-edge"], known)
    downstream.listen_to(session, ["xx/a-edge", "xx/b-edge"], known)
    assert asked == ["xx/a-edge/_meta/streams", "xx/b-edge/_meta/streams"]
    downstream.listen_to(session, ["xx/a-edge"], set())
    assert asked[2:] == ["xx/a-edge/_meta/streams"]


def test_the_traffic_to_the_c2_systems_is_measured_with_no_browser_open(monkeypatch):
    from api import topology
    looked = []

    async def own_fact(session):
        return {"trust_chain": None}

    async def one_round(seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(topology, "_own_fact", own_fact)
    monkeypatch.setattr(topology, "_record_own_fact", lambda fact: None)
    monkeypatch.setattr(topology, "listen_to", lambda *args: None)
    monkeypatch.setattr(topology, "c2_nodes", lambda: looked.append(1) or [])
    monkeypatch.setattr(topology.asyncio, "sleep", one_round)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(topology._publish_loop(SimpleNamespace(close=lambda: None)))
    assert looked == [1]
