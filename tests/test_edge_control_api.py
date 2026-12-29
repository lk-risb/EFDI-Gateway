"""The gateway's edge-control endpoint: it imports, validates the target and the action."""

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import edge_control  # noqa: E402


def test_target_pattern():
    ok = edge_control._TARGET_RE
    assert ok.match("XX/UNIT/SITE-A-EDGE")
    for bad in ("", "/x", "a//b", "a b", "a/*", "a/$x"):
        assert not ok.match(bad)


def test_only_known_actions():
    assert edge_control._ACTIONS == {"status", "restart", "restart_pod", "config", "exec", "reboot", "logs", "update", "os_update", "self_destruct"}


def test_signed_command_copies_match():
    edge = ROOT.parent / "EFDI-Edge" / "compose" / "control" / "signed_command.py"
    if edge.exists():
        assert edge.read_bytes() == (ROOT / "compose" / "zenoh-admin" / "api" / "signed_command.py").read_bytes()


def test_identity_falls_back_to_the_router_pod_key(tmp_path, monkeypatch):
    own, tls = tmp_path / "own", tmp_path / "tls"
    own.mkdir(); tls.mkdir()
    monkeypatch.setattr(edge_control, "_OWN_CERT_DIR", str(own))
    monkeypatch.setattr(edge_control, "_ROUTER_TLS_DIR", str(tls))
    monkeypatch.setenv("PARTNER_NAMESPACE", "hq")
    try:
        edge_control._identity()
        raise AssertionError("no identity should be a 503")
    except edge_control.HTTPException as exc:
        assert exc.status_code == 503
    (tls / "pod-key.pem").write_bytes(b"K"); (tls / "pod-cert.pem").write_bytes(b"C")
    assert edge_control._identity() == (b"K", b"C")
    (own / "hq-key.pem").write_bytes(b"K2"); (own / "hq-cert.pem").write_bytes(b"C2")
    assert edge_control._identity() == (b"K2", b"C2")        # the client identity wins when it exists


def test_topology_records_own_fact_without_a_trust_chain():
    from api import topology
    fact = {"namespace": "gateway1", "router_zid": "ab12", "parent_namespace": None, "role": "hq", "children": [],
            "healthy": True, "neighbors": [], "local_routers": [], "config_fields": None, "trust_chain": None, "version": 1, "ts": 1.0}
    topology._OWN_NAMESPACE = "gateway1"
    topology._TOPOLOGY.clear()
    topology._record_own_fact(fact)
    assert [n["namespace"] for n in topology._snapshot_nodes()] == ["gateway1"]
    topology._TOPOLOGY.clear()


def test_topology_names_routers_by_netbird_host_and_does_not_publish_addresses(monkeypatch):
    from api import topology
    record = {"sessions": [
        {"whatami": "router", "peer": "fc2d3616", "links": [{"src": "tls/100.64.10.2:50176", "dst": "tls/100.64.10.1:7447"}]},
        {"whatami": "router", "peer": "546538c8", "links": [{"src": "tls/100.64.10.2:50177", "dst": "tls/100.64.10.1:7448"}]},
        {"whatami": "router", "peer": "5fd7ff09", "links": [{"src": "tls/100.64.10.2:7447", "dst": "tls/100.64.10.7:57818"}]},
        {"whatami": "client", "peer": "ee33f40f", "links": [{"src": "tcp/127.0.0.1:7448", "dst": "tcp/127.0.0.1:36526"}]},
    ]}
    neighbors = topology._neighbors_from_router_record(record)
    monkeypatch.setitem(topology._PEER_NAMES, "at", __import__("time").monotonic())
    monkeypatch.setitem(topology._PEER_NAMES, "names", {"100.64.10.1": "swarm1.example.org", "100.64.10.7": "site-b.example.org"})
    topology._remember_hosts(neighbors, {("100.64.10.1", 7447), ("100.64.10.1", 7448)})
    assert all("address" not in n for n in neighbors)                       # raw addresses are not part of the published fact
    assert topology._LOCAL_HOSTS["5fd7ff09"] == {"layer": "edge", "host": "site-b.example.org", "port": 57818}
    assert topology._LOCAL_HOSTS["fc2d3616"]["layer"] == topology._LOCAL_HOSTS["546538c8"]["layer"] == "upstream"
    assert topology._LOCAL_HOSTS["fc2d3616"]["host"] == topology._LOCAL_HOSTS["546538c8"]["host"] == "swarm1.example.org"
    assert "ee33f40f" not in topology._LOCAL_HOSTS                          # loopback clients have no address
    topology._LOCAL_HOSTS.clear()


def test_layers_edge_gateway_upstream():
    from api import topology
    hq = {"namespace": "gateway1", "router_zid": "aa", "role": "hq", "reported": True}
    peer = {"namespace": "router:bb", "router_zid": "bb", "role": "peer", "reported": False}
    local = {"namespace": "router:cc", "router_zid": "cc", "role": "peer", "reported": False, "local_to": "gateway1"}
    far = {"namespace": "router:dd", "router_zid": "dd", "role": "peer", "reported": False}
    assert topology._layer(hq, None) == "gateway"
    assert topology._layer(peer, {"layer": "edge"}) == "edge"
    assert topology._layer(peer, {"layer": "upstream"}) == "upstream"
    assert topology._layer(local, None) == "upstream"
    assert topology._layer(far, None) == "upstream"


def test_resolve_endpoints_parses_and_ignores_garbage(monkeypatch):
    from api import topology
    monkeypatch.setattr(topology.socket, "getaddrinfo", lambda host, port, *a: [(2, 1, 6, "", ("100.1.2.3", port))])
    topology._ENDPOINT_CACHE.clear()
    assert topology._resolve_endpoints(["tls/zenoh.example:7447", "bogus", "tcp/127.0.0.1:7448", 5]) == {("100.1.2.3", 7447), ("100.1.2.3", 7448)}


def test_old_edge_answer_gets_an_update_hint():
    old = edge_control._with_skew_hint({"ok": False, "error": "unknown action: 'config'"})
    assert "Update the edge" in old["hint"]
    assert "hint" not in edge_control._with_skew_hint({"ok": True})


def test_config_is_an_action_with_its_own_wait():
    assert "config" in edge_control._ACTIONS and edge_control._ANSWER_WAIT_S["config"] == 20


def test_arguments_are_checked_before_anything_is_sent():
    v = edge_control.validate_args
    v("status", {}); v("reboot", {}); v("restart_pod", {}); v("restart", {"service": "edge-udp-ingress"}); v("logs", {"service": "edge-control", "lines": 50})
    v("update", {"to": "v1.2.0"}); v("update", {"rollback": True}); v("exec", {"argv": ["uptime"]}); v("exec", {"shell": "df -h", "timeout_s": 30})
    v("config", {"set": {"EDGE_BUFFER_SAMPLES": 500}})
    bad = [("nope", {}), ("restart", {}), ("restart", {"service": "../x"}), ("logs", {"service": "a", "lines": 0}), ("logs", {"service": "a", "lines": 501}),
           ("update", {}), ("update", {"to": "v1", "rollback": True}), ("update", {"to": "--evil"}), ("update", {"to": "a b"}),
           ("exec", {}), ("exec", {"argv": ["a"], "shell": "b"}), ("exec", {"argv": []}), ("exec", {"argv": [1]}), ("exec", {"shell": "  "}),
           ("exec", {"shell": "x", "timeout_s": 0}), ("exec", {"shell": "x", "timeout_s": 901}), ("exec", {"shell": "x", "timeout_s": True}),
           ("config", {}), ("config", {"set": {"lower": 1}}), ("status", [])]
    for action, args in bad:
        try:
            v(action, args)
        except ValueError:
            continue
        raise AssertionError((action, args))


def test_the_answer_is_waited_for_as_long_as_the_action_can_take():
    w = edge_control.wait_seconds
    assert w("status", {}) == 20 and w("restart", {}) == 150 and w("update", {"to": "v1"}) == 30
    assert w("exec", {"shell": "x", "timeout_s": 120}) == 130 and w("exec", {"shell": "x"}) == 70 and w("exec", {"shell": "x", "timeout_s": 5000}) == 910


def test_self_destruct_needs_the_typed_confirmation_and_is_never_a_fleet_job():
    import pytest as _pytest
    edge_control.validate_args("self_destruct", {"confirm": "WIPE site-a"})
    for bad in ({}, {"confirm": "wipe x"}, {"confirm": "WIPE"}, {"confirm": "WIPE a b"}, {"confirm": "WIPE x", "extra": 1}):
        with _pytest.raises(ValueError):
            edge_control.validate_args("self_destruct", bad)
    assert edge_control.SINGLE_ROUTER_ONLY == {"self_destruct"}


def test_every_command_has_a_wait_time_and_no_other():
    assert set(edge_control._ANSWER_WAIT_S) == edge_control.edge_commands.ACTIONS == edge_control._ACTIONS
