"""Gateway peers (Config page): two gateways of one prefix replicate over a direct link, with no rule on the swarm.

Checked with the access-list evaluator (api/access_tools.evaluate) on the real rendered config: a peer mirrors the other gateway's root and its
lease tokens, never writes into this gateway's root, never carries a gateway's own raw frames and commands, history or backfill, never the router admin space.
What else the swarm may bring crosses it too (tests/test_access_table.py)."""

import os
import pathlib
import sys

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from api import access_tools as tools  # noqa: E402
from api import router_apply, router_config  # noqa: E402

OWN = "xx/org/gateway4"
PEER = "xx/org/gateway3"


def _fields(**extra) -> router_config.ConfigFields:
    values = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                  partner_namespace="gateway4", inbound_namespace="gateway4", namespace_prefix="xx/org", publish_prefix="xx/org",
                  verify_name_on_connect=False, plugins_loading_enabled=False, trusted_peers=["swarm-router"],
                  gateway_peers=["gateway3: tls/192.0.2.30:7447"])
    values.update(extra)
    return router_config.ConfigFields(**values)


@pytest.fixture
def rendered(monkeypatch):
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    return lambda **extra: router_config.render(_fields(**extra))


def _why(acl, message, flow, key, name="gateway3"):
    return tools.evaluate(acl, name, "tls", message, flow, key)["decision"]


def test_a_peer_mirrors_the_other_root_and_its_leases(rendered):
    acl = json5.loads(rendered())["access_control"]
    assert _why(acl, "put", "ingress", f"{PEER}/air/x/tracks/v1") == "allow"            # gateway3's tracks come in
    assert _why(acl, "put", "egress", f"{OWN}/air/x/tracks/v1") == "allow"              # ours go out to it
    assert _why(acl, "declare_subscriber", "ingress", f"{OWN}/air/x/tracks/v1") == "allow"
    assert _why(acl, "liveliness_token", "ingress", "xx/org/_lease/translate/abc/0100-gateway3") == "allow"
    assert _why(acl, "liveliness_token", "egress", "xx/org/_lease/translate/abc/0100-gateway4") == "allow"


def test_a_peer_never_writes_our_root_nor_private_keys_nor_admin(rendered):
    acl = json5.loads(rendered())["access_control"]
    for message in ("put", "delete", "liveliness_token", "declare_queryable", "reply"):
        assert _why(acl, message, "ingress", f"{OWN}/air/x/tracks/v1") == "deny", message
    for key in (f"{PEER}/raw/asterix/cat48", f"{OWN}/raw/asterix/cat48", f"{PEER}/ctl/cmd", f"{PEER}/_history/raw/x", f"{PEER}/_backfill/x",
                f"{PEER}/raw/x/@adv/pub/1"):
        assert _why(acl, "put", "ingress", key) == "deny", key
        assert _why(acl, "put", "egress", key) == "deny", key
    assert _why(acl, "query", "egress", "@/router/local") == "deny"


def test_a_stranger_gets_nothing_from_the_peer_rules(rendered):
    acl = json5.loads(rendered())["access_control"]
    assert _why(acl, "put", "ingress", f"{PEER}/air/x/tracks/v1", name="stranger") == "deny"


def test_peers_round_trip_through_the_live_config(rendered, monkeypatch):
    text = rendered(gateway_peers=["gateway3: tls/192.0.2.30:7447", "gateway5"])
    data = json5.loads(text)
    assert "tls/192.0.2.30:7447#efdi_gateway_peer=gateway3" in data["connect"]["endpoints"]
    monkeypatch.setattr(router_config, "prefix", lambda: "xx/org")
    monkeypatch.setattr(router_config, "data_prefix", lambda: "xx/org")
    back = router_config.extract(text)
    assert back.gateway_peers == ["gateway3: tls/192.0.2.30:7447", "gateway5"]
    assert back.fabric_endpoints == [] and not router_apply.requires_remote_link(back)      # a peer that is down never rolls an apply back


@pytest.mark.parametrize("bad", [dict(gateway_peers=["gw-edge"]), dict(gateway_peers=["gateway3: tcp/192.0.2.30:7447"]),
                                 dict(gateway_peers=["gateway3", "gateway3"]), dict(gateway_peers=["swarm-router"]),
                                 dict(gateway_peers=["a b"])])
def test_bad_peer_lines_are_refused(bad):
    with pytest.raises(ValueError):
        _fields(**bad)


def test_a_new_peer_is_reported_as_widening():
    change = tools.change_summary(_fields(gateway_peers=[]), _fields())
    assert "gateway peer gateway3 added" in change["widening"]
