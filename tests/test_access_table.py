"""Who may do what on this router, with every field of the Config page filled in. One line per promise, judged on the rendered config: a rule that is written
but attached to nobody changes a line here."""

import os
import pathlib
import sys

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from api import access_tools, router_config  # noqa: E402

OWN = "xx/org/gateway1"
FIELDS = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi", partner_namespace="gateway1",
              inbound_namespace="in/org", namespace_prefix="xx/org", publish_prefix="xx/org", verify_name_on_connect=False, plugins_loading_enabled=False,
              edge_routers=["xx/unit/a-edge", "xx/unit/b-edge", "xx/org/inter1/r-edge", "xx/org/u1-inter/r-edge"], removed_edges=["xx/org/inter1/gone-edge", "xx/org/u1-inter/gone-edge", "xx/unit/old-edge"],
              trusted_peers=["swarm1", "swarm2"], partners=["lv: air/**", "ee"],
              upstream_limits=["swarm2: out=raw/**; in=_meta/**"], share_keys=["from/xx/org/**"], gateway_peers=["gateway2: tls/192.0.2.30:7447"])
READ, SEND = "declare_subscriber", "put"
NAMED = "xx/org/u1-inter/r-edge"
T2 = "xx/org/inter1/r-edge"          # an edge router behind a T2: listed by its full root, no certificate subject of its own


@pytest.fixture(scope="module")
def table(acl):
    return acl()


@pytest.fixture(scope="module")
def acl():
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    yield lambda **change: json5.loads(router_config.render(router_config.ConfigFields(**{**FIELDS, **change})))["access_control"]
    monkeypatch.undo()


# name, message, direction (in: from that router to us), key, allowed
@pytest.mark.parametrize("name,message,way,key,allowed", [
    # an edge router sends its own data up, and nothing else
    ("a-edge", SEND, "in", "xx/unit/a-edge/raw/udp/x", True),
    ("a-edge", SEND, "in", "xx/unit/a-edge/raw/udp/x/@adv/pub/1", True),
    ("a-edge", SEND, "in", f"{OWN}/air/x/tracks/v1", False),
    ("a-edge", SEND, "in", "in/org/x", False),
    ("a-edge", SEND, "in", "from/xx/org/x", False),
    ("a-edge", SEND, "out", f"{OWN}/air/x/tracks/v1", False),
    ("a-edge", READ, "in", f"{OWN}/air/x/tracks/v1", False),
    ("a-edge", "query", "in", "@/1/router", False),
    # it may carry a neighbour's data, but a command key is written by this gateway only
    ("a-edge", SEND, "in", "xx/unit/b-edge/raw/udp/x", True),
    ("a-edge", SEND, "in", "xx/unit/b-edge/ctl/cmd", False),
    ("a-edge", SEND, "in", "xx/unit/a-edge/ctl/cmd", False),
    ("a-edge", "delete", "in", "xx/unit/b-edge/ctl/cmd", False),
    ("a-edge", SEND, "out", "xx/unit/a-edge/ctl/cmd", True),
    ("a-edge", READ, "in", "xx/unit/b-edge/ctl/cmd", True),
    ("a-edge", SEND, "in", "xx/unit/a-edge/@topology", False),                            # only gateways draw the map
    ("a-edge", READ, "in", "xx/org/gateway1/@topology", False),
    # a command for any listed edge may leave toward the swarm, once its listener has asked for it from there
    ("swarm1", READ, "in", "xx/unit/a-edge/ctl/cmd", True),
    ("swarm1", READ, "in", f"{T2}/ctl/cmd", True),
    ("swarm1", SEND, "out", f"{T2}/ctl/cmd", True),
    ("swarm1", READ, "in", "xx/org/inter1/other-edge/ctl/cmd", False),                 # not listed: not approved, no command
    ("swarm1", SEND, "out", "xx/org/inter1/other-edge/ctl/cmd", False),
    # removed: its data stops here, the order to stop still reaches it, and its answer comes back
    ("swarm1", SEND, "in", "xx/org/inter1/gone-edge/raw/asterix/cat48", False),
    ("swarm1", SEND, "in", "xx/org/inter1/gone-edge/raw/udp/ingress/@adv/pub/1", False),
    ("swarm1", SEND, "in", "xx/unit/old-edge/raw/udp/ingress", False),
    ("swarm1", SEND, "in", "xx/org/inter1/gone-edge/air/007-009/fused/unknown/aircraft/unknown/1/sapient/tracks/v1", False),
    ("swarm1", SEND, "in", "xx/org/inter1/gone-edge/land/x/tracks/v1/@adv/pub/1", False),
    ("swarm1", SEND, "in", "xx/unit/old-edge/sea/x/tracks/v1", False),
    ("swarm1", SEND, "in", "xx/org/inter1/gone-edge/ctl/status", True),
    ("swarm1", "liveliness_token", "in", "xx/org/inter1/gone-edge/_meta/alive/cot", True),
    ("swarm1", SEND, "out", "xx/org/inter1/gone-edge/ctl/cmd", True),
    ("swarm1", READ, "in", "xx/org/inter1/gone-edge/ctl/cmd", True),
    ("swarm1", SEND, "in", "xx/org/inter1/gone-edge/ctl/cmd", False),
    ("old-edge", SEND, "in", "xx/unit/old-edge/raw/udp/ingress", False),
    # what an edge behind a T2 sends arrives through the swarm; a command from there does not
    ("swarm1", SEND, "in", f"{T2}/air/x/tracks/v1", True),
    ("swarm1", SEND, "in", f"{T2}/raw/asterix/cat48", True),
    ("swarm1", SEND, "in", f"{T2}/ctl/status", True),
    ("swarm1", "liveliness_token", "in", f"{T2}/_meta/alive/cot", True),
    ("swarm1", SEND, "in", f"{T2}/ctl/cmd", False),
    ("swarm1", "delete", "in", f"{T2}/ctl/cmd", False),
    ("swarm1", SEND, "in", f"{T2}/ctl/cmd/@adv/pub/1", False),
    # Zenoh takes one path, by way of the swarm or of another gateway: what the swarm may carry, the other gateway may too, a command (signed) included
    ("gateway2", SEND, "in", f"{T2}/raw/asterix/cat48", True),
    ("gateway2", SEND, "in", f"{T2}/raw/asterix/cat48/@adv/pub/1", True),
    ("gateway2", SEND, "in", f"{T2}/ctl/status", True),
    ("gateway2", SEND, "in", f"{T2}/ctl/cmd", True),
    ("gateway2", READ, "in", f"{T2}/ctl/cmd", True),
    ("gateway2", SEND, "out", f"{T2}/ctl/cmd", True),
    ("gateway2", SEND, "out", f"{T2}/raw/asterix/cat48", True),
    ("swarm1", SEND, "out", f"{T2}/air/x/tracks/v1", False),
    # it has no subject here: a certificate of that name from our CA gets nothing, and a direct edge cannot carry its keys
    ("r-edge", SEND, "in", f"{T2}/air/x", False),
    ("r-edge", READ, "in", f"{T2}/ctl/cmd", False),
    ("a-edge", SEND, "in", f"{T2}/air/x", False),
    ("a-edge", SEND, "in", f"{T2}/ctl/cmd", False),
    ("a-edge", SEND, "out", f"{T2}/ctl/cmd", False),
    # the same behind a T2 with the name of its unit
    ("swarm1", READ, "in", f"{NAMED}/ctl/cmd", True),
    ("swarm1", SEND, "out", f"{NAMED}/ctl/cmd", True),
    ("swarm1", SEND, "in", f"{NAMED}/air/x/tracks/v1", True),
    ("swarm1", SEND, "in", f"{NAMED}/ctl/status", True),
    ("swarm1", SEND, "in", f"{NAMED}/ctl/cmd", False),
    ("swarm1", "delete", "in", f"{NAMED}/ctl/cmd", False),
    ("swarm1", SEND, "in", f"{NAMED}/ctl/cmd/@adv/pub/1", False),
    ("swarm1", SEND, "in", "xx/org/u1-inter/gone-edge/raw/asterix/cat48", False),
    ("swarm1", SEND, "out", "xx/org/u1-inter/other-edge/ctl/cmd", False),
    ("gateway2", SEND, "in", f"{NAMED}/ctl/cmd", True),
    ("a-edge", SEND, "in", f"{NAMED}/air/x", False),
    ("r-edge", SEND, "in", f"{NAMED}/air/x", False),
    # a T2 itself never dials this gateway: its own name and the name of its router get nothing here, and command nobody
    *[(name, message, way, key, False) for name in ("u1-inter", "u1-inter-router1", "inter1", "inter1-router1") for message, way, key in (
        (SEND, "in", f"{NAMED}/ctl/cmd"), (SEND, "in", f"{NAMED}/air/x"), (SEND, "in", f"{T2}/ctl/cmd"), (SEND, "in", "xx/unit/a-edge/ctl/cmd"), (READ, "in", f"{NAMED}/ctl/cmd"),
        (READ, "in", f"{OWN}/air/x/tracks/v1"), (SEND, "in", f"{OWN}/air/x/tracks/v1"), (SEND, "out", f"{NAMED}/ctl/cmd"), ("query", "in", "@/1/router"))],
    # a partner reads what its line says and writes to its own place only
    ("lv", READ, "in", f"{OWN}/air/x/tracks/v1", True),
    ("lv", SEND, "out", f"{OWN}/air/x/tracks/v1", True),
    ("lv", READ, "in", f"{OWN}/land/x/tracks/v1", False),
    ("ee", READ, "in", f"{OWN}/land/x/tracks/v1", True),
    ("lv", SEND, "in", f"{OWN}/air/x/tracks/v1", False),
    ("lv", SEND, "in", "in/org/lv/x", True),
    ("lv", SEND, "in", "in/org/ee/x", False),
    ("lv", READ, "in", "in/org/ee/x", False),
    ("lv", "query", "in", "@/1/router", False),
    ("lv", READ, "in", "xx/unit/a-edge/raw/udp/x", False),
    # a swarm router: we read everything it carries, it never writes our data
    ("swarm1", SEND, "in", "zz/replay/x", True),
    ("swarm1", READ, "out", "zz/replay/x", True),
    ("swarm1", SEND, "in", f"{OWN}/air/x/tracks/v1", False),
    ("swarm1", SEND, "in", f"{OWN}/air/x/tracks/v1/@adv/pub/1", False),
    ("swarm1", "declare_queryable", "in", f"{OWN}/air/x/tracks/v1/@adv/pub/1", False),
    ("swarm1", "declare_queryable", "in", "zz/replay/x/@adv/pub/1", True),
    ("swarm1", "query", "in", f"{OWN}/air/x/tracks/v1/@adv/pub/1", True),
    ("swarm1", "reply", "out", f"{OWN}/air/x/tracks/v1/@adv/pub/1", True),
    ("swarm1", SEND, "out", f"{OWN}/raw/x", True),
    ("swarm1", SEND, "out", "xx/unit/a-edge/ctl/cmd", True),
    ("swarm1", SEND, "out", "xx/unit/a-edge/raw/udp/x", False),
    ("swarm1", SEND, "out", "from/xx/org/x", True),
    ("swarm1", READ, "in", "from/xx/org/x", True),
    ("swarm1", SEND, "in", "xx/org/gateway2/@topology", True),
    ("swarm1", SEND, "in", "xx/org/gateway2/@config/v1", False),                          # no program reads a config from a router any more
    # who feeds a C2 is agreed with tokens, which carry no data
    ("swarm1", "liveliness_token", "in", "xx/org/_lease/c2/x", True),
    ("swarm1", "liveliness_token", "out", "xx/org/_lease/c2/x", True),
    ("swarm1", "liveliness_token", "out", "xx/_lease/c2/x", False),
    ("swarm1", SEND, "out", "xx/org/_lease/c2/x", False),
    # the limits hold for the router they name
    ("swarm2", SEND, "out", f"{OWN}/raw/x", False),
    ("swarm2", SEND, "out", f"{OWN}/raw/x/@adv/pub/1", False),
    ("swarm2", SEND, "out", f"{OWN}/air/x/tracks/v1", True),
    ("swarm2", SEND, "in", f"{OWN}/_meta/x", False),
    # another gateway mirrors, but not what is private
    ("gateway2", SEND, "in", "xx/org/gateway2/air/x/tracks/v1", True),
    ("gateway2", SEND, "out", f"{OWN}/air/x/tracks/v1", True),
    ("gateway2", SEND, "out", f"{OWN}/raw/x", False),
    ("gateway2", SEND, "in", f"{OWN}/air/x/tracks/v1", False),
    ("gateway2", SEND, "in", "xx/org/inter1/gone-edge/air/x/tracks/v1", False),           # removed here: not by way of another gateway either
    ("gateway2", SEND, "in", "xx/org/inter1/gone-edge/raw/asterix/cat48", False),
    ("gateway2", SEND, "in", "xx/org/gateway2/raw/x", False),                             # what a gateway keeps for itself
    ("gateway2", SEND, "in", "xx/org/gateway2/ctl/x", False),
    ("gateway2", SEND, "in", "xx/org/peer-lv/raw/asterix/cat48", False),                  # what its relay made of a partner's data
    ("gateway2", SEND, "out", "xx/org/peer-lv/raw/asterix/cat48", False),
    ("gateway2", SEND, "in", f"{T2}/air/_history/x", False),
    ("gateway2", "reply", "in", "zz/replay/_backfill/x", False),
    ("gateway2", "query", "in", "@/router/local", False),
    # an edge that dials one of the two, a partner's data and what we share with a partner
    ("gateway2", SEND, "in", "xx/unit/a-edge/raw/udp/x", True),
    ("gateway2", SEND, "out", "xx/unit/a-edge/raw/udp/x", True),
    ("gateway2", SEND, "in", "zz/replay/x", True),
    ("gateway2", SEND, "out", "zz/replay/x", True),
    ("gateway2", READ, "in", "**", True),
    ("gateway2", SEND, "in", "from/xx/org/x", True),
    ("gateway2", SEND, "out", "from/xx/org/x", True),
    # a certificate that is on no list
    ("stranger", SEND, "in", f"{OWN}/air/x/tracks/v1", False),
    ("stranger", READ, "in", f"{OWN}/air/x/tracks/v1", False),
    ("stranger", READ, "in", "in/org/x", False),
])
def test_who_may_do_what(table, name, message, way, key, allowed):
    said = access_tools.evaluate(table, name, "tls", message, {"in": "ingress", "out": "egress"}[way], key)
    assert said["decision"] == ("allow" if allowed else "deny"), said


def test_a_limit_in_one_direction_leaves_the_other_open(acl):
    limited = acl(upstream_limits=["swarm2: out=raw/**"])
    assert [r["id"] for r in limited["rules"] if r["id"].startswith("upstream-")] == ["upstream-swarm2-no-out"]


def test_every_rule_is_attached_to_somebody(table):
    used = {rule for policy in table["policies"] for rule in policy["rules"]}
    assert {rule["id"] for rule in table["rules"]} == used
    assert {subject["id"] for subject in table["subjects"]} - {s for policy in table["policies"] for s in policy["subjects"]} == {"mtls-peer"}


@pytest.mark.parametrize("change,words", [
    ({"inbound_namespace": f"{OWN}/in"}, "could not write to it"),                       # a read-only partner would have no place to write
    ({"share_keys": ["in/org/x/**"]}, "share a key outside them"),
    ({"share_keys": [f"{OWN}/air/**"]}, "share a key outside them"),
])
def test_a_field_that_would_open_our_own_data_is_refused(acl, change, words):
    with pytest.raises(Exception, match=words):
        acl(**change)


def test_a_partner_that_reads_everything_needs_no_list_of_trusted_peers(acl):
    acl(partners=["ee"], trusted_peers=[], upstream_limits=[], edge_routers=[], gateway_peers=[], share_keys=[])


def test_no_partner_is_no_reason_to_refuse_an_inbound_place_inside_our_data(acl):
    acl(inbound_namespace=OWN, partners=[], share_keys=[])
