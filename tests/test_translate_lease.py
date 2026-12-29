"""Two gateways of one prefix: one translates each source, the other stays subscribed; the lease keys sit outside every gateway's root."""
import os
import pathlib
import sys

import json5

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/generated", "compose/generated/protocols", "compose/bridges/vendors/random", "compose/zenoh-admin"):
    sys.path.insert(0, str(ROOT / sub))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from protocols.vendors.random import feed_lease as fl  # noqa: E402
import relay_bridge as relay  # noqa: E402
from api import router_config  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_lease_keys_sit_under_the_prefix_not_the_gateway_root():
    lease = fl.FeedLease(None, "xx/org/unit/gateway4", fl.safe_target("xx/unit/site-a-edge"), "gateway4", kind="translate")
    assert lease.key == "xx/org/unit/_lease/translate/xx-unit-site-a-edge/" + lease.me
    assert lease.watch == "xx/org/unit/_lease/translate/xx-unit-site-a-edge/*"
    assert not lease.key.startswith("xx/org/unit/gateway4/")
    c2 = fl.FeedLease(None, "xx/org/unit/gateway3", "abc", "gateway3")
    assert c2.key.startswith("xx/org/unit/_lease/c2-feeder/abc/")         # the C2 feeder lease moved out of <root>/_meta too


def test_two_gateways_agree_who_translates_and_the_other_takes_over(monkeypatch):
    monkeypatch.setenv("EFDI_LEASE_MEMBERS", "gateway3,gateway4")
    clock = Clock()
    a = fl.FeedLease(None, "xx/org/unit/gateway3", "partner-a", "gateway3", now=clock, log=lambda *a, **k: None, kind="translate")
    b = fl.FeedLease(None, "xx/org/unit/gateway4", "partner-a", "gateway4", now=clock, log=lambda *a, **k: None, kind="translate")
    for one in (a, b):
        one._enabled, one._started = True, 0.0
        one.on_token(a.key, True)
        one.on_token(b.key, True)
    assert not a.holding() and not b.holding()          # listening first
    clock.t = fl.SETTLE_S + 1
    assert a.holding() and not b.holding()              # exactly one
    b.on_token(a.key, False)
    assert b.holding()


def test_without_a_lease_view_every_gateway_translates():
    leases = fl.Leases(None, "xx/org/unit/gateway4", log=lambda *a, **k: None)
    assert leases.holding("partner-a") and leases.holding("xx/unit/x-edge")    # fail open: no session, no lease, translate


def test_the_relay_never_takes_a_lease_token_for_peer_data():
    kind, out = relay.route_payload("xa/army/_lease/translate/x/0100-gw", b"{}", "xa", root="xx/org/unit/gateway4", skip=(), prefix="xx/org/unit")
    assert (kind, out) == ("", [])


def test_the_lease_rule_is_outside_the_data_root_and_survives_a_receive_only_limit(monkeypatch):
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    fields = router_config.ConfigFields(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                                 partner_namespace="gateway4", inbound_namespace="xx/in", namespace_prefix="xx/org/unit", publish_prefix="xx/org/unit",
                                 verify_name_on_connect=False, plugins_loading_enabled=False, trusted_peers=["swarm-x"],
                                 upstream_limits=["swarm-x: out=**; confirm-tracks"])
    acl = json5.loads(router_config.render(fields))["access_control"]
    rules = {r["id"]: r for r in acl["rules"]}
    assert rules["pod-lease"]["key_exprs"] == ["xx/org/unit/_lease/**"]
    assert set(rules["pod-lease"]["flows"]) == {"ingress", "egress"} and "put" not in rules["pod-lease"]["messages"]
    trusted = [p for p in acl["policies"] if "pod-upstream-read" in p["rules"]][0]
    assert "pod-lease" in trusted["rules"] and trusted["subjects"] == ["trusted-peers"]
    denies = [k for r in acl["rules"] if r["permission"] == "deny" for k in r["key_exprs"]]
    assert all(k.startswith("xx/org/unit/gateway4/") or k.startswith("@") for k in denies), denies
