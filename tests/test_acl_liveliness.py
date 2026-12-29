"""Presence tokens are liveliness messages, a separate ACL message type: a default-deny router drops them unless the rules name them."""

import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

LIVELINESS = {"liveliness_token", "declare_liveliness_subscriber", "liveliness_query"}


def template_rule_messages(rule_id: str) -> set[str]:
    text = (ROOT / "examples" / "zenoh-router.json5.tmpl").read_text()
    match = re.search(r'id: "%s",[^\n]*\n\s*messages: \[([^\]]*)\]' % re.escape(rule_id), text)
    assert match, rule_id
    return set(re.findall(r'"([a-z_]+)"', match.group(1)))


def test_template_rules_that_carry_data_also_carry_presence():
    for rule_id in ("pod-firstparty", "pod-inbound", "pod-local-read"):
        assert LIVELINESS <= template_rule_messages(rule_id), rule_id


def test_the_router_neither_searches_for_routers_nor_tells_a_neighbour_the_addresses_of_the_others():
    text = (ROOT / "examples" / "zenoh-router.json5.tmpl").read_text()
    assert "scouting: { multicast: { enabled: false }, gossip: { enabled: false } }," in text
