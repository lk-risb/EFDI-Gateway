"""Edge routers: own namespace only, nothing of the pod's data (api/router_access.py edge_acl)."""

import os
import pathlib
import sys

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import router_access, router_config  # noqa: E402


def _fields(**extra) -> router_config.ConfigFields:
    values = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                  partner_namespace="gateway1", inbound_namespace="XX/CMD", namespace_prefix="XX/ORG",
                  publish_prefix="XX/ORG", verify_name_on_connect=False, plugins_loading_enabled=False)
    values.update(extra)
    return router_config.ConfigFields(**values)


def _render(monkeypatch, **extra) -> str:
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    return router_config.render(_fields(**extra))


def test_no_edge_routers_changes_nothing(monkeypatch):
    acl = json5.loads(_render(monkeypatch))["access_control"]
    assert not [r for r in acl["rules"] if r["id"].startswith("edge-")]
    assert [s["id"] for s in acl["subjects"]] == ["mtls-peer", "local-tcp"]


def test_an_edge_router_may_only_send_up_and_listen_for_one_command_key(monkeypatch):
    acl = json5.loads(_render(monkeypatch, edge_routers=["XX/UNIT/SITE-A-EDGE"]))["access_control"]
    rules = {r["id"]: r for r in acl["rules"]}
    up = rules["edge-site-a-edge-up"]
    assert up["flows"] == ["ingress"] and up["key_exprs"] == ["XX/UNIT/SITE-A-EDGE/**", "XX/UNIT/SITE-A-EDGE/**/@adv/**"]
    assert "declare_subscriber" not in up["messages"] and "query" not in up["messages"]        # the edge cannot subscribe or ask
    assert rules["edge-site-a-edge-pull"]["flows"] == ["egress"]                            # only the gateway asks
    # `@adv` chunks are verbatim: without these the edge buffer's cache queryable and liveliness token are blocked and nothing is ever recovered
    assert "XX/UNIT/SITE-A-EDGE/**/@adv/**" in rules["edge-site-a-edge-pull"]["key_exprs"]
    assert rules["edge-site-a-edge-ctl"]["key_exprs"] == ["XX/UNIT/SITE-A-EDGE/ctl/cmd"]
    assert rules["edge-site-a-edge-ctl"]["messages"] == ["put"] and rules["edge-site-a-edge-ctl"]["flows"] == ["egress"]
    assert rules["edge-site-a-edge-ctl-listen"]["messages"] == ["declare_subscriber"]
    deny = rules["edge-site-a-edge-no-pod-data"]
    assert deny["permission"] == "deny" and deny["flows"] == ["egress", "ingress"]
    assert set(deny["key_exprs"]) == {"XX/ORG/gateway1/**", "XX/CMD/**", "@/**"}
    subject = next(s for s in acl["subjects"] if s["id"] == "edge-site-a-edge")
    assert subject["cert_common_names"] == ["SITE-A-EDGE"]
    policy = next(p for p in acl["policies"] if p["subjects"] == ["edge-site-a-edge"])
    assert policy["rules"][-1] == "edge-site-a-edge-no-pod-data" and len(policy["rules"]) == 5


def test_trusted_peers_switch_the_broad_rules_to_those_names_only(monkeypatch):
    legacy = json5.loads(_render(monkeypatch, edge_routers=["XX/UNIT/E1-edge"]))["access_control"]
    broad = next(p for p in legacy["policies"] if "pod-firstparty" in p["rules"] and "pod-local-read" not in p["rules"])
    assert broad["subjects"] == ["mtls-peer"]                                                  # nothing listed: as before
    strict = json5.loads(_render(monkeypatch, edge_routers=["XX/UNIT/E1-edge"], trusted_peers=["zenoh1", "zenoh.nb"]))["access_control"]
    broad = next(p for p in strict["policies"] if "pod-firstparty" in p["rules"] and "pod-local-read" not in p["rules"])
    assert broad["subjects"] == ["trusted-peers"]
    trusted = next(s for s in strict["subjects"] if s["id"] == "trusted-peers")
    assert trusted["cert_common_names"] == ["zenoh1", "zenoh.nb"]
    assert not any(p["subjects"] == ["mtls-peer"] for p in strict["policies"])                 # an unlisted certificate gets nothing
    assert router_config.extract(_render(monkeypatch, trusted_peers=["zenoh1"])).trusted_peers == ["zenoh1"]


def test_the_edge_routers_survive_a_render_and_an_older_hand_written_rule_is_read(monkeypatch):
    rendered = _render(monkeypatch, edge_routers=["XX/UNIT/SITE-A-EDGE", "XX/UNIT/SITE-A-2-edge"])
    assert router_config.extract(rendered).edge_routers == ["XX/UNIT/SITE-A-EDGE", "XX/UNIT/SITE-A-2-edge"]
    legacy = json5.loads(_render(monkeypatch))
    legacy["access_control"]["rules"].append({"id": "edge-site-a", "messages": ["put"], "flows": ["ingress"],
                                              "permission": "allow", "key_exprs": ["XX/UNIT/SITE-A-EDGE/**"]})
    assert router_config.extract(json5.dumps(legacy)).edge_routers == ["XX/UNIT/SITE-A-EDGE"]


@pytest.mark.parametrize("bad", [["SITE-A-EDGE"], ["XX/UNIT/a b"], ["XX/UNIT/x-edge", "OTHER/SP/x-edge"], ["XX/UNIT/A_b-edge", "XX/UNIT/a-b-edge"]])
def test_bad_edge_routers_are_refused(bad):
    with pytest.raises(ValueError):
        _fields(edge_routers=bad)


def test_a_new_identity_keeps_the_endpoints_quic_and_edge_routers_of_the_live_config(monkeypatch, tmp_path):
    from api import certs_bootstrap
    live = _fields(fabric_endpoints=["tls/zenoh1.example.org:7447"], fabric_endpoint="tls/zenoh1.example.org:7447", enable_quic=True,
                   edge_routers=["XX/UNIT/SITE-A-EDGE"])
    live.inbound_namespace = "gateway1"                  # followed the partner namespace
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    path = tmp_path / "config.json5"
    path.write_text(router_config.render(live))
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(path))
    fresh = certs_bootstrap._identity_fields("gateway2", "XX/ORG")
    assert fresh.partner_namespace == "gateway2" and fresh.inbound_namespace == "gateway2"
    assert fresh.fabric_endpoints == ["tls/zenoh1.example.org:7447"] and fresh.enable_quic
    assert fresh.edge_routers == ["XX/UNIT/SITE-A-EDGE"]


def test_a_new_identity_keeps_every_setting_that_is_not_the_identity(monkeypatch, tmp_path):
    """Named from the model, so a field added later cannot be forgotten: a new certificate once dropped the gateway peers and their rules."""
    from api import certs_bootstrap
    changed = dict(mtls_port=7441, local_tcp_port=7442, fabric_endpoints=["tls/zenoh1.example.org:7447"], fabric_endpoint="tls/zenoh1.example.org:7447",
                   swarm_endpoints=["tls/swarm-a.example.org:7447"], verify_name_on_connect=True, plugins_loading_enabled=False, enable_quic=True, quic_port=7455,
                   mqtt_enabled=True, mqtt_bind="127.0.0.1:1884", link_lease_ms=20000, link_keep_alive=5, edge_routers=["xx/sp/a-edge"],
                   trusted_peers=["zenoh1", "swarm-a"], partners=["partner-a"], removed_edges=["xx/sp/old-edge"], upstream_limits=["swarm-a: out=raw/**"], share_keys=["from/xx/org/**"],
                   gateway_peers=["gateway2: tls/gateway2.example.org:7447"])
    identity = {"partner_namespace", "inbound_namespace", "namespace_prefix", "publish_prefix", "fabric_tls_profile"}
    assert set(changed) | identity == set(router_config.ConfigFields.model_fields), "a new setting: say here what a new certificate does with it"
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    path = tmp_path / "config.json5"
    path.write_text(router_config.render(_fields(**changed)))
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(path))
    live, fresh = router_config.extract(path.read_text()).model_dump(), certs_bootstrap._identity_fields("gateway2", "XX/ORG").model_dump()
    assert {k for k in changed if fresh[k] != live[k]} == set()


def test_a_first_identity_starts_from_defaults(monkeypatch, tmp_path):
    from api import certs_bootstrap
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(tmp_path / "missing.json5"))
    fresh = certs_bootstrap._identity_fields("hq", "XX/ORG")
    assert fresh.fabric_endpoints == [] and fresh.edge_routers == [] and not fresh.enable_quic


def test_an_edge_namespace_inside_the_inbound_namespace_is_not_cut_off(monkeypatch):
    acl = json5.loads(_render(monkeypatch, edge_routers=["XX/UNIT/SITE-A-EDGE"], inbound_namespace="XX/UNIT"))["access_control"]
    deny = next(r for r in acl["rules"] if r["id"].endswith("-no-pod-data"))
    assert "XX/UNIT/**" not in deny["key_exprs"]                    # a deny there would also hit the edge's own namespace
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    with pytest.raises(ValueError):                               # an edge root inside the pod's own data root is refused
        router_config.render(_fields(edge_routers=["XX/ORG/gateway1/site-edge"]))


@pytest.mark.parametrize("bad", [["XX/UNIT/SITE-A"], ["XX/UNIT/site-inter"], ["XX/UNIT/site-gateway"]])
def test_only_names_ending_in_edge_can_be_listed_as_edge_routers(bad):
    with pytest.raises(ValueError):
        _fields(edge_routers=bad)


def test_an_edge_name_can_never_be_a_trusted_peer():
    with pytest.raises(ValueError):
        _fields(trusted_peers=["SITE-A-EDGE"])
    assert _fields(trusted_peers=["zenoh_up", "zenoh1.nb.example.org"]).trusted_peers == ["zenoh_up", "zenoh1.nb.example.org"]


def test_mqtt_plugin_is_dormant_by_default_and_survives_a_new_identity(monkeypatch, tmp_path):
    from api import certs_bootstrap
    assert "mqtt" not in json5.loads(_render(monkeypatch))["plugins"]
    on = _render(monkeypatch, mqtt_enabled=True, mqtt_bind="0.0.0.0:1884")
    plugin = json5.loads(on)["plugins"]["mqtt"]
    assert plugin["port"] == "0.0.0.0:1884" and plugin["scope"].endswith("/raw/mqtt")
    path = tmp_path / "config.json5"
    path.write_text(on)
    monkeypatch.setattr(router_config, "CONFIG_PATH", str(path))
    fresh = certs_bootstrap._identity_fields("gateway2", "XX/ORG")
    assert fresh.mqtt_enabled and fresh.mqtt_bind == "0.0.0.0:1884"
    with pytest.raises(ValueError):
        _fields(mqtt_bind="localhost:1883;x")


def test_policy_signer_expiry_is_reported_from_the_certificate(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    from api import pki
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "signer")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - timedelta(days=20)).not_valid_after(now + timedelta(days=8))
            .sign(key, hashes.SHA256()))
    path = tmp_path / "signer.pem"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setattr(pki, "_POLICY_CERT", path)
    assert 7.5 < pki._policy_signer_expiry()["days_left"] < 8.1
    monkeypatch.setattr(pki, "_POLICY_CERT", tmp_path / "missing.pem")
    assert pki._policy_signer_expiry() == {"expires_at": None, "days_left": None}


def test_listed_edge_routers_without_trusted_peers_get_a_warning():
    assert router_access.strict_warnings(_fields(edge_routers=["XX/UNIT/SITE-A-EDGE"]))
    assert not router_access.strict_warnings(_fields(edge_routers=["XX/UNIT/SITE-A-EDGE"], trusted_peers=["zenoh1.nb.example.org"]))
    assert not router_access.strict_warnings(_fields())


def test_require_strict_turns_the_warning_into_a_refusal(monkeypatch):
    fields = _fields(edge_routers=["XX/UNIT/SITE-A-EDGE"])
    with pytest.raises(router_access.HTTPException) as err:         # strict, no switch
        router_access.refuse_if_required(fields)
    assert err.value.status_code == 422
    monkeypatch.setenv("EFDI_REQUIRE_STRICT", "0")           # the old switch does nothing any more
    with pytest.raises(router_access.HTTPException):
        router_access.refuse_if_required(fields)


def test_a_partner_reads_the_data_root_but_may_not_write_it(monkeypatch):
    rendered = _render(monkeypatch, partners=["rom-partner"], trusted_peers=["zenoh_up"])
    data = json5.loads(rendered)["access_control"]
    rules = {r["id"]: r for r in data["rules"]}
    assert rules["partner-rom-partner-no-write"]["permission"] == "deny"
    assert {"put", "delete", "declare_queryable"} <= set(rules["partner-rom-partner-no-write"]["messages"])
    assert rules["partner-rom-partner-no-write"]["flows"] == ["ingress"]
    assert rules["partner-rom-partner-inbound"]["key_exprs"] == ["XX/CMD/rom-partner/**"]
    assert "put" not in rules["partner-rom-partner-read-in"]["messages"]
    assert router_config.extract(rendered).partners == ["rom-partner"]


def test_partner_names_are_checked():
    with pytest.raises(ValueError):
        _fields(partners=["x-edge"])
    with pytest.raises(ValueError):
        _fields(partners=["a"], trusted_peers=["a"])
    with pytest.raises(ValueError):
        _fields(partners=["a b"])


def test_one_or_two_swarm_routers_for_every_nato_member_fit():
    endpoints = [f"tls/swarm-{n}.example.org:7447" for n in range(64)]
    peers = [f"swarm-{n}.example.org" for n in range(64)]
    fields = _fields(fabric_endpoints=endpoints, trusted_peers=peers)
    assert len(fields.fabric_endpoints) == 64 and len(fields.trusted_peers) == 64
    with pytest.raises(ValueError):
        _fields(fabric_endpoints=[f"tls/h{n}.x:7447" for n in range(129)])


def test_a_partner_scope_limits_what_it_reads_and_survives_a_render(monkeypatch):
    rendered = _render(monkeypatch, partners=["rom-partner: air/**, land/**", "pol-partner"], trusted_peers=["zenoh_up"])
    rules = {r["id"]: r for r in json5.loads(rendered)["access_control"]["rules"]}
    assert rules["partner-rom-partner-read-in"]["key_exprs"] == ["XX/ORG/gateway1/air/**", "XX/ORG/gateway1/land/**"]
    assert rules["partner-rom-partner-read-out"]["key_exprs"] == ["XX/ORG/gateway1/air/**", "XX/ORG/gateway1/land/**"]
    assert rules["partner-pol-partner-read-in"]["key_exprs"] == ["XX/ORG/gateway1/**"]
    assert router_config.extract(rendered).partners == ["rom-partner: air/**, land/**", "pol-partner"]


def test_a_partner_scope_needs_strict_mode(monkeypatch):
    with pytest.raises(ValueError, match="strict mode"):
        _render(monkeypatch, partners=["rom-partner: air/**"])


@pytest.mark.parametrize("bad", ["a: ../x", "a: /x", "a: x y"])
def test_bad_partner_scopes_are_refused(bad):
    with pytest.raises(ValueError):
        _fields(partners=[bad])


def test_more_than_one_trusted_ca_warns_when_partners_are_listed(monkeypatch, tmp_path):
    (tmp_path / "ca-roots.pem").write_text("-----BEGIN CERTIFICATE-----\nA\n-----END CERTIFICATE-----\n" * 2)
    monkeypatch.setattr(router_config, "ROUTER_TLS_DIR", str(tmp_path))
    assert router_access.partner_ca_warnings(_fields(partners=["x"], trusted_peers=["u"]))
    assert not router_access.partner_ca_warnings(_fields(trusted_peers=["u"]))
    (tmp_path / "ca-roots.pem").write_text("-----BEGIN CERTIFICATE-----\nA\n-----END CERTIFICATE-----\n")
    assert not router_access.partner_ca_warnings(_fields(partners=["x"], trusted_peers=["u"]))


def test_the_agreement_digest_is_the_same_for_the_same_lines_and_changes_with_any_rule(monkeypatch, tmp_path):
    monkeypatch.setattr(router_config, "ROUTER_TLS_DIR", str(tmp_path))
    one = router_access.partner_agreement(_fields(partners=["b: air/**", "a"], trusted_peers=["u"]))
    again = router_access.partner_agreement(_fields(partners=["a", "b: air/**"], trusted_peers=["u"]))      # order of lines does not matter
    assert one["digest"] == again["digest"] and len(one["digest"].split()) == 16
    assert router_access.partner_agreement(_fields(partners=["a", "b: land/**"], trusted_peers=["u"]))["digest"] != one["digest"]
    assert router_access.partner_agreement(_fields(partners=["a", "b: air/**"], trusted_peers=["u", "v"]))["digest"] != one["digest"]
    assert one["partners"][0]["write"] == "XX/CMD/a/**"


def test_link_lease_is_not_written_unless_set_and_round_trips_when_set(monkeypatch):
    plain = json5.loads(_render(monkeypatch))
    assert "unicast" not in plain["transport"]                       # Zenoh's own 10 s lease stays
    set_ = json5.loads(_render(monkeypatch, link_lease_ms=20000, link_keep_alive=5))
    assert set_["transport"]["unicast"] == {"lease": 20000, "keep_alive": 5}
    back = router_config.extract(_render(monkeypatch, link_lease_ms=20000, link_keep_alive=5))
    assert (back.link_lease_ms, back.link_keep_alive) == (20000, 5)
    assert router_config.extract(_render(monkeypatch)).link_lease_ms == 0
    only_lease = json5.loads(_render(monkeypatch, link_lease_ms=8000))["transport"]["unicast"]
    assert only_lease == {"lease": 8000, "keep_alive": 4}


def test_link_lease_outside_the_sane_range_is_refused():
    import pytest
    from pydantic import ValidationError
    for bad in ({"link_lease_ms": 500}, {"link_lease_ms": 500000}, {"link_keep_alive": 99}):
        with pytest.raises(ValidationError):
            _fields(**bad)


def test_edge_mesh_is_automatic_with_two_edges(monkeypatch):
    roots = ["XX/UNIT/A-EDGE", "XX/UNIT/B-EDGE"]
    acl = json5.loads(_render(monkeypatch, edge_routers=roots))["access_control"]
    up = next(r for r in acl["rules"] if r["id"] == "edge-mesh-up")
    assert up["flows"] == ["ingress"] and set(up["key_exprs"]) == {"XX/UNIT/A-EDGE/**", "XX/UNIT/A-EDGE/**/@adv/**", "XX/UNIT/B-EDGE/**", "XX/UNIT/B-EDGE/**/@adv/**"}
    assert not any(k.endswith("/ctl/cmd") for k in up["key_exprs"])                      # the mesh-up rule is what edges WRITE: never a command key
    rules = {r["id"]: r for r in acl["rules"]}
    deny = rules["edge-no-command-write"]                                                # no edge certificate may write any command key
    assert deny["permission"] == "deny" and deny["flows"] == ["ingress"] and set(deny["key_exprs"]) == {f"{r}/ctl/cmd" for r in roots}
    out = rules["edge-mesh-ctl"]                                                         # but a command for an unreachable edge may leave over another edge's link
    assert out["permission"] == "allow" and out["flows"] == ["egress"] and out["messages"] == ["put"] and set(out["key_exprs"]) == {f"{r}/ctl/cmd" for r in roots}
    assert any("edge-mesh-ctl" in p["rules"] and set(p["subjects"]) == {"edge-a-edge", "edge-b-edge"} for p in acl["policies"])
    listen = rules["edge-mesh-ctl-listen"]                                               # and the gateway must learn that a router behind an edge listens for it
    assert listen["permission"] == "allow" and listen["flows"] == ["ingress"] and listen["messages"] == ["declare_subscriber"] and set(listen["key_exprs"]) == {f"{r}/ctl/cmd" for r in roots}
    assert any("edge-mesh-ctl-listen" in p["rules"] and set(p["subjects"]) == {"edge-a-edge", "edge-b-edge"} for p in acl["policies"])
    policy = next(p for p in acl["policies"] if "edge-mesh-up" in p["rules"])
    assert set(policy["subjects"]) == {"edge-a-edge", "edge-b-edge"}
    assert router_config.extract(_render(monkeypatch, edge_routers=roots)).edge_routers == roots        # the mesh rules do not add or lose a router on reload
    assert "edge-mesh-up" not in {r["id"] for r in json5.loads(_render(monkeypatch, edge_routers=roots[:1]))["access_control"]["rules"]}      # one edge: nothing to relay


def test_commands_may_leave_toward_the_upstream_routers_for_listed_edges_only(monkeypatch):
    acl = json5.loads(_render(monkeypatch, edge_routers=["XX/UNIT/A-EDGE"], trusted_peers=["zenoh1.nb.example.org"]))["access_control"]
    rule = next(r for r in acl["rules"] if r["id"] == "pod-edge-ctl-upstream")
    assert rule == {"id": "pod-edge-ctl-upstream", "messages": ["put"], "flows": ["egress"], "permission": "allow", "key_exprs": ["XX/UNIT/A-EDGE/ctl/cmd"]}
    assert any("pod-edge-ctl-upstream" in p["rules"] and p["subjects"] == ["trusted-peers"] for p in acl["policies"])
    none = json5.loads(_render(monkeypatch, trusted_peers=["zenoh1.nb.example.org"]))["access_control"]
    assert not any(r["id"] == "pod-edge-ctl-upstream" for r in none["rules"])
