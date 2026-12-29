"""Swarm routers on the new EFDI root (api/router_config.py SWARM_TLS): per-endpoint TLS on the dial only, round trip through the live
config, kept by a certificate apply, never sent to the edge routers, and no own-root writes from an upstream."""

import os
import pathlib
import sys

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from api import router_config  # noqa: E402

ROOT_KEY = "XX/ORG/gateway1"


def _fields(**extra) -> router_config.ConfigFields:
    values = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=["tls/zenoh1.nb.example.org:7448"],
                  swarm_endpoints=["tls/100.64.0.4:7447"], fabric_tls_profile="efdi", partner_namespace="gateway1",
                  inbound_namespace="XX/CMD", namespace_prefix="XX/ORG", publish_prefix="XX/ORG", verify_name_on_connect=False,
                  plugins_loading_enabled=False, edge_routers=["XX/UNIT/SP-A-edge", "XX/UNIT/SP-B-edge"],
                  trusted_peers=["swarm1-router1", "swarm4-router1"], partners=["xb-gateway"], share_keys=["from/xa/**"],
                  upstream_limits=["swarm4-router1: out=raw/**"])
    values.update(extra)
    return router_config.ConfigFields(**values)


@pytest.fixture
def live(monkeypatch, tmp_path):
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    path = tmp_path / "config.json5"
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(path))
    text = router_config.render(_fields())
    path.write_text(text)
    return path, text


def test_only_the_swarm_dial_carries_its_own_tls(live):
    _, text = live
    data = json5.loads(text)
    eps = data["connect"]["endpoints"]
    assert eps == ["tls/zenoh1.nb.example.org:7448", "tls/100.64.0.4:7447" + router_config.SWARM_TLS]
    tls = data["transport"]["link"]["tls"]
    assert tls["root_ca_certificate"] == "/etc/zenoh/tls/ca-roots.pem"            # listener and other dials unchanged
    assert tls["connect_certificate"] == "/etc/zenoh/tls/pod-cert.pem"
    assert tls["verify_name_on_connect"] is False                                # global check untouched; the swarm dial checks its own


def test_round_trip(live):
    _, text = live
    got = router_config.extract(text)
    assert got.swarm_endpoints == ["tls/100.64.0.4:7447"]
    assert got.fabric_endpoints == ["tls/zenoh1.nb.example.org:7448"]
    assert got.fabric_tls_profile == "efdi"
    assert got.upstream_limits == ["swarm4-router1: out=raw/**"] and got.share_keys == ["from/xa/**"]
    # namespace_prefix comes from a state file, not from the config, so compare what the router reads: links, TLS and the ACL
    again = json5.loads(router_config.render(got.model_copy(update=dict(namespace_prefix="XX/ORG", publish_prefix="XX/ORG"))))
    first = json5.loads(text)
    for part in ("connect", "listen", "access_control"):
        assert again[part] == first[part]
    assert again["transport"]["link"]["tls"] == first["transport"]["link"]["tls"]


def test_a_hand_edited_endpoint_is_refused_not_silently_dropped(live):
    _, text = live
    edited = text.replace("verify_name_on_connect=true", "verify_name_on_connect=false")
    with pytest.raises(ValueError):
        router_config.extract(edited)


@pytest.mark.parametrize("bad", ["tls/1.2.3.4:7447#root_ca_certificate_file=/etc/passwd", "quic/1.2.3.4:7447", "tcp/1.2.3.4:7447"])
def test_the_webui_cannot_pass_paths_or_other_schemes(bad):
    with pytest.raises(ValueError):
        _fields(swarm_endpoints=[bad])


def test_edges_are_not_told_to_dial_a_swarm_router(live):
    from api import fleet_intent
    mesh = fleet_intent._mesh_block()
    assert mesh is not None
    assert not any("100.64.0.4" in g for g in mesh.get("gateways", []))
    from api import deploy_credentials, fleet_inventory
    assert fleet_inventory.edge_targets() and deploy_credentials.allowed_router_names()    # the live config still parses for every reader


def test_a_certificate_apply_keeps_the_swarm_link_and_the_limits(live, monkeypatch):
    from api import certs_bootstrap
    path, _ = live
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(path))
    kept = certs_bootstrap._identity_fields("gateway1", "XX/ORG")
    assert kept.swarm_endpoints == ["tls/100.64.0.4:7447"]
    assert kept.upstream_limits == ["swarm4-router1: out=raw/**"]
    assert kept.share_keys == ["from/xa/**"] and kept.partners == ["xb-gateway"]
    assert kept.edge_routers and kept.trusted_peers
    again = router_config.render(kept)
    assert "upstream-swarm4-router1-no-out" in again and router_config.SWARM_TLS in again


def test_an_upstream_cannot_write_into_the_own_data_root(live):
    from api import access_tools as tools
    acl = json5.loads(live[1])["access_control"]
    for key in (f"{ROOT_KEY}/air/x/tracks/v1", f"{ROOT_KEY}/air/x/tracks/v1/@adv/pub/x"):
        assert tools.evaluate(acl, "swarm4-router1", "tls", "put", "ingress", key)["decision"] == "deny"
    assert tools.evaluate(acl, "swarm4-router1", "tls", "put", "ingress", "xb/replay/tracks")["decision"] == "allow"
    assert tools.evaluate(acl, "swarm4-router1", "tls", "put", "egress", f"{ROOT_KEY}/air/x/tracks/v1")["decision"] == "allow"
    assert tools.evaluate(acl, "swarm4-router1", "tls", "declare_queryable", "ingress", "xb/x/@adv/pub/y")["decision"] == "allow"
