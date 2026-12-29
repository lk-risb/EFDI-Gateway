"""Managed-router config activation and hierarchy path regression tests."""

import os
import pathlib
import sys


ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import certs_bootstrap, router_apply, router_config, topology  # noqa: E402


def fields(namespace: str = "hq") -> router_config.ConfigFields:
    return router_config.ConfigFields(
        mtls_port=7447,
        local_tcp_port=7448,
        fabric_endpoint="",
        fabric_endpoints=[],
        fabric_tls_profile="efdi",
        partner_namespace=namespace,
        inbound_namespace=namespace,
        namespace_prefix="XX/CMD",
        publish_prefix="XX/CMD",
        verify_name_on_connect=False,
        plugins_loading_enabled=True,
    )


ENV_WRITES: list = []      # what apply_rendered_config asked the control agent to write (reset by configure_state_paths)


def configure_state_paths(monkeypatch, tmp_path):
    current = tmp_path / "config.json5"
    current.write_text("old-config")
    prefix = tmp_path / "namespace-prefix"
    prefix.write_text("XX/CMD\n")
    data_prefix = tmp_path / "data-prefix"
    data_prefix.write_text("XX/CMD\n")
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(current))
    monkeypatch.setattr(router_apply, "LAST_KNOWN_GOOD_PATH", str(tmp_path / "config.last-known-good"))
    monkeypatch.setattr(router_config, "PREFIX_FILE", str(prefix))
    monkeypatch.setattr(router_config, "DATA_PREFIX_FILE", str(data_prefix))
    monkeypatch.setattr(router_apply, "validate_rendered_config", lambda _: (True, "accepted"))
    monkeypatch.setattr(router_apply, "restart_native_processes", lambda: [])
    ENV_WRITES.clear()
    monkeypatch.setattr(router_apply, "_control", lambda path, method="GET", body=None: ENV_WRITES.append((path, method, body)) or {"ok": True})
    return current


def test_atomic_write_handles_single_file_bind_mount(monkeypatch, tmp_path):
    target = tmp_path / "mounted-config"
    target.write_text("old")

    def busy_replace(_source, _target):
        raise OSError(router_apply.errno.EBUSY, "mount point is busy")

    monkeypatch.setattr(router_apply.os, "replace", busy_replace)

    router_apply.atomic_write(str(target), "new")

    assert target.read_text() == "new"
    assert list(tmp_path.iterdir()) == [target]


def test_safe_apply_activates_only_after_preflight_and_health(monkeypatch, tmp_path):
    current = configure_state_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(router_apply, "restart_router_container", lambda: (True, None))
    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: True)

    result = router_apply.apply_rendered_config("new-config", fields(), restart_native=True)

    assert result["status"] == "applied"
    assert current.read_text() == "new-config"
    assert (tmp_path / "config.last-known-good").read_text() == "old-config"


def test_the_bridges_get_the_list_of_edge_routers_once_the_router_runs_with_it(monkeypatch, tmp_path):
    configure_state_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(router_apply, "restart_router_container", lambda: (True, None))
    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: True)
    wanted = fields()
    wanted.edge_routers = ["XX/CMD/A-edge", "XX/CMD/B-edge"]
    router_apply.apply_rendered_config("new-config", wanted, restart_native=True)
    file = tmp_path / "edge-roots"
    assert file.read_text() == "XX/CMD/A-edge\nXX/CMD/B-edge\n"
    assert file.stat().st_mode & 0o777 == 0o640                     # the services run as another user, in the same group

    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: False)
    router_apply.apply_rendered_config("bad-config", fields(), restart_native=True)
    assert file.read_text() == "XX/CMD/A-edge\nXX/CMD/B-edge\n"      # rolled back: the old list still holds


def test_a_gateway_that_never_applied_a_list_writes_it_when_the_console_starts(monkeypatch, tmp_path):
    configure_state_paths(monkeypatch, tmp_path)
    listed = fields()
    listed.edge_routers = ["XX/CMD/A-edge"]
    monkeypatch.setattr(router_config, "read_fields", lambda: listed)
    router_apply.write_edge_roots()
    assert (tmp_path / "edge-roots").read_text() == "XX/CMD/A-edge\n"
    monkeypatch.setattr(router_config, "read_fields", lambda: (_ for _ in ()).throw(ValueError("not a config yet")))
    router_apply.write_edge_roots()                                 # a new gateway without a config: nothing to say, and no crash
    assert "write_edge_roots()" in (ROOT / "compose/zenoh-admin/api/main.py").read_text()


def test_the_plaintext_profile_has_no_cert_material(monkeypatch):
    """"plaintext" is the one profile with no certs at all,
    confirmed live against a real zenohd (eclipse/zenoh:1.9.0): empty
    transport.link.tls paths are harmless as long as every listen/connect
    endpoint uses tcp:// rather than tls://. The mesh-facing listen port
    (bound 0.0.0.0) must render as tcp://, not tls://, for this profile —
    every other profile keeps tls:// there."""
    monkeypatch.setattr(router_config, "TEMPLATE_PATH",
        str(ROOT / "examples" / "zenoh-router.json5.tmpl"),
    )
    sandbox = fields()
    sandbox.fabric_tls_profile = "plaintext"
    rendered = router_config.render(sandbox)
    assert '"tcp/0.0.0.0:7447"' in rendered
    assert '"tls/0.0.0.0:7447"' not in rendered
    assert 'certificate: ""' in rendered

    parsed = router_config.extract(rendered)

    assert parsed.fabric_tls_profile == "plaintext"
    assert parsed.mtls_port == 7447
    assert parsed.local_tcp_port == 7448


def test_the_name_the_plaintext_profile_had_before_is_still_understood(monkeypatch):
    """compose/.env of an installed gateway and a browser with the old page still say "ltu-local"."""
    from api import config, publish_script
    old = router_config.ConfigFields(**{**fields().model_dump(), "fabric_tls_profile": "ltu-local"})
    assert old.fabric_tls_profile == "plaintext"
    request = publish_script.PublishScriptRequest(router_endpoint="tcp/zenoh1.example:7447", cert_dir="/opt/efdi-certs", tls_profile="ltu-local",
                                                  rows=[publish_script.PublishRow(topic="slot/health/v1", message="hello")])
    assert request.tls_profile == "plaintext"
    monkeypatch.setenv("EFDI_LOCAL_FABRIC_ENDPOINTS", '["tcp/zenoh1.example.org:7447"]')
    monkeypatch.setenv("EFDI_LOCAL_FABRIC_PROFILE", "ltu-local")
    monkeypatch.setenv("EFDI_LOCAL_FABRIC_LABEL", "Test network")
    assert config._fabric_presets() == [{"label": "Test network", "endpoints": ["tcp/zenoh1.example.org:7447"], "profile": "plaintext"}]


def test_efdi_profile_still_uses_mtls_on_the_mesh_facing_port(monkeypatch):
    """Regression guard alongside the sandbox test above: relabeling "efdi"
    and switching the mesh-facing listen scheme to a computed
    value (ZENOH_LISTEN_ENDPOINTS) must not silently drop mTLS for the real
    profiles."""
    monkeypatch.setattr(router_config, "TEMPLATE_PATH",
        str(ROOT / "examples" / "zenoh-router.json5.tmpl"),
    )
    rendered = router_config.render(fields())
    assert '"tls/0.0.0.0:7447"' in rendered
    assert '"tcp/0.0.0.0:7447"' not in rendered
    assert rendered.count('certificate: "/etc/zenoh/tls/pod-cert.pem"') == 2

    parsed = router_config.extract(rendered)

    assert parsed.fabric_tls_profile == "efdi"
    assert parsed.mtls_port == 7447
    assert parsed.local_tcp_port == 7448


def test_cert_bootstrap_upload_targets_a_real_non_plaintext_profile():
    """certs_bootstrap.py's upload endpoint writes an uploaded CA/cert/key to
    /etc/zenoh/tls/{ca-roots,pod-cert,pod-key}.pem and then applies
    _BOOTSTRAP_TLS_PROFILE. If that profile were ever repointed at a
    plaintext one (or at a profile whose paths don't match what was just
    written), the uploaded cert would sit on disk unused and the router
    would stay silently unsecured — exactly the near-miss this test exists
    to catch before it ships again."""
    profile = router_config.TLS_PROFILES[certs_bootstrap._BOOTSTRAP_TLS_PROFILE]
    assert not profile.get("plaintext")
    assert profile["listen_certificate"] == "/etc/zenoh/tls/pod-cert.pem"
    assert profile["listen_private_key"] == "/etc/zenoh/tls/pod-key.pem"
    assert profile["connect_certificate"] == "/etc/zenoh/tls/pod-cert.pem"
    assert profile["connect_private_key"] == "/etc/zenoh/tls/pod-key.pem"
    assert profile["root_ca"] == "/etc/zenoh/tls/ca-roots.pem"


def test_remote_fabric_requires_link_recovery():
    remote = fields()
    remote.fabric_endpoint = "tls/parent:7447"
    remote.fabric_endpoints = ["tls/parent:7447"]

    assert router_apply.requires_remote_link(remote) is True
    assert router_apply.requires_remote_link(fields()) is False


def test_safe_apply_restores_last_known_good_when_candidate_is_unhealthy(monkeypatch, tmp_path):
    current = configure_state_paths(monkeypatch, tmp_path)
    health_results = iter([False, True])
    monkeypatch.setattr(router_apply, "restart_router_container", lambda: (True, None))
    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: next(health_results))

    result = router_apply.apply_rendered_config("bad-config", fields(), restart_native=True)

    assert result["status"] == "rolled_back"
    assert result["rolled_back"] is True
    assert current.read_text() == "old-config"


def test_federated_apply_rolls_back_when_management_link_does_not_recover(monkeypatch, tmp_path):
    current = configure_state_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(router_apply, "restart_router_container", lambda: (True, None))
    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: True)
    monkeypatch.setattr(router_apply, "wait_for_remote_router_link", lambda _: False)

    result = router_apply.apply_rendered_config(
        "isolated-config",
        fields(),
        restart_native=True,
        preserve_management=True,
    )

    assert result["status"] == "rolled_back"
    assert "remote management link" in result["error"]
    assert current.read_text() == "old-config"


def test_zenoh_19_router_record_reports_only_router_links():
    neighbors = topology._neighbors_from_router_record({
        "sessions": [
            {
                "peer": "aabbcc",
                "whatami": "router",
                "links": [{"src": "tls/10.0.0.1:7447", "dst": "tls/10.0.0.2:7447"}],
            },
            {
                "peer": "ddeeff",
                "whatami": "client",
                "links": [{"src": "tcp/127.0.0.1:7448", "dst": "tcp/127.0.0.1:40000"}],
            },
        ],
    })

    assert neighbors == [{
        "router_zid": "aabbcc",
        "address": ("10.0.0.2", 7447),        # local only: used to look up a display name, removed before the fact is published
        "whatami": "router",
        "link_count": 1,
        "protocols": ["tls"],
        "local": False,
    }]


def test_loopback_router_link_is_marked_local():
    neighbors = topology._neighbors_from_router_record({
        "sessions": [{
            "peer": "aabbcc",
            "whatami": "router",
            "links": [{"src": "tcp/127.0.0.1:7448", "dst": "tcp/127.0.0.1:38124"}],
        }],
    })

    assert neighbors[0]["local"] is True


def test_extra_router_on_the_gateway_is_a_node_with_its_own_links():
    gateway = {
        "namespace": "gw", "router_zid": "aa", "parent_namespace": None, "role": "hq", "children": [],
        "healthy": True, "online": True, "last_seen_seconds": 0, "config_fields": None, "reported": True,
        "neighbors": [{"router_zid": "bb", "whatami": "router", "link_count": 1, "protocols": ["tcp"]}],
        "local_routers": [{
            "router_zid": "bb",
            "neighbors": [
                {"router_zid": "aa", "whatami": "router", "link_count": 1, "protocols": ["tcp"]},
                {"router_zid": "cc", "whatami": "router", "link_count": 1, "protocols": ["tls"]},
            ],
        }],
    }

    nodes, edges = topology._transport_edges([gateway])

    by_zid = {node["router_zid"]: node["namespace"] for node in nodes}
    assert set(by_zid) == {"aa", "bb", "cc"}
    assert next(n for n in nodes if n["router_zid"] == "bb")["local_to"] == "gw"
    pairs = {(e["source"], e["target"]): e["protocols"] for e in edges}
    assert pairs[tuple(sorted(("gw", by_zid["bb"])))] == ["tcp"]
    assert pairs[tuple(sorted((by_zid["bb"], by_zid["cc"])))] == ["tls"]


def test_local_router_records_are_bounded_and_validated():
    records = topology._safe_local_routers(
        [{"router_zid": "bb", "neighbors": [{"router_zid": "cc", "whatami": "router"}]}, {"router_zid": "not hex"}, "x"]
    )

    assert [r["router_zid"] for r in records] == ["bb"]
    assert records[0]["neighbors"][0]["router_zid"] == "cc"


def test_apply_writes_the_owned_values_to_the_services_environment(monkeypatch, tmp_path):
    """The Zenoh Config page owns the namespace, prefixes and local endpoint: an apply must put them where the services read them."""
    current = configure_state_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(router_apply, "restart_router_container", lambda: (True, None))
    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: True)
    moved = fields()
    moved.local_tcp_port = 7500
    result = router_apply.apply_rendered_config("new-config", moved, restart_native=True)
    assert result["status"] == "applied" and result["native_process_restart_failures"] == []
    ((path, method, body),) = ENV_WRITES
    assert (path, method) == ("/v1/config", "PUT")
    assert body["values"]["PARTNER_NAMESPACE"] == moved.partner_namespace
    assert body["values"]["NAMESPACE_PREFIX"] == "XX/CMD" and body["values"]["ZENOH_LOCAL_ENDPOINT"] == "tcp/127.0.0.1:7500"


def test_a_failed_environment_write_is_reported_not_hidden(monkeypatch, tmp_path):
    configure_state_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(router_apply, "restart_router_container", lambda: (True, None))
    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("control agent down")

    monkeypatch.setattr(router_apply, "_control", boom)
    result = router_apply.apply_rendered_config("new-config", fields(), restart_native=False)
    assert result["status"] == "applied"
    assert any("environment file not updated" in f for f in result["native_process_restart_failures"])
