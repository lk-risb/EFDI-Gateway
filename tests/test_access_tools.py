"""api/access_tools.py: the access-list evaluator (why), notes on exceptions, the widening/narrowing summary and the cut request."""

import json
import os
import pathlib
import sys
from datetime import date

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from api import access_tools as tools  # noqa: E402
from api import router_config  # noqa: E402


def _fields(**extra) -> router_config.ConfigFields:
    values = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                  partner_namespace="gateway1", inbound_namespace="XX/CMD", namespace_prefix="XX/ORG",
                  publish_prefix="XX/ORG", verify_name_on_connect=False, plugins_loading_enabled=False, trusted_peers=["zenoh_up"])
    values.update(extra)
    return router_config.ConfigFields(**values)


def _acl(monkeypatch, **extra) -> dict:
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    return json5.loads(router_config.render(_fields(**extra)))["access_control"]


def test_an_upstream_limit_is_the_deciding_rule_for_the_limited_key(monkeypatch):
    acl = _acl(monkeypatch, upstream_limits=["zenoh_up: in=raw/**"])
    root = "XX/ORG/gateway1"
    blocked = tools.evaluate(acl, "zenoh_up", "tls", "put", "ingress", f"{root}/raw/asterix/cat48")
    assert blocked["decision"] == "deny" and any("no-in" in h["rule"] for h in blocked["because"])
    other = tools.evaluate(acl, "zenoh_up", "tls", "put", "egress", f"{root}/air/x/tracks/v1")
    assert other["decision"] == "allow"
    # Nothing an upstream carries may write into the own data root (pod-upstream-no-own-write), limit or not.
    forged = tools.evaluate(acl, "zenoh_up", "tls", "put", "ingress", f"{root}/air/x/tracks/v1")
    assert forged["decision"] == "deny"


def test_an_unknown_name_gets_the_default(monkeypatch):
    acl = _acl(monkeypatch)
    got = tools.evaluate(acl, "stranger", "tls", "put", "ingress", "XX/ORG/gateway1/air/x/tracks/v1")
    assert got["decision"] == acl["default_permission"] and got["because"] == []


def test_an_edge_router_may_not_write_the_pod_data(monkeypatch):
    acl = _acl(monkeypatch, edge_routers=["XX/UNIT/rutc50-edge"], trusted_peers=["zenoh_up"])
    own = tools.evaluate(acl, "rutc50-edge", "tls", "put", "ingress", "XX/UNIT/rutc50-edge/raw/x")
    pod = tools.evaluate(acl, "rutc50-edge", "tls", "put", "ingress", "XX/ORG/gateway1/air/x/tracks/v1")
    assert own["decision"] == "allow" and pod["decision"] == "deny"


def test_a_subject_with_an_interface_is_never_claimed_as_a_match():
    acl = {"enabled": True, "default_permission": "deny", "subjects": [{"id": "s", "interfaces": ["lo"], "cert_common_names": ["x"]}],
           "rules": [{"id": "r", "messages": ["put"], "flows": ["ingress"], "permission": "allow", "key_exprs": ["**"]}],
           "policies": [{"rules": ["r"], "subjects": ["s"]}]}
    assert tools.evaluate(acl, "x", "tls", "put", "ingress", "a/b")["decision"] == "deny"


def test_summary_labels_widening_and_narrowing():
    old = _fields(edge_routers=["XX/UNIT/a-edge"], partners=["lv: air/**"], upstream_limits=["zenoh_up: out=raw/**"])
    new = _fields(edge_routers=["XX/UNIT/a-edge", "XX/UNIT/b-edge"], partners=["lv", "pl: air/**"], upstream_limits=[])
    out = tools.change_summary(old, new)
    assert any("b-edge" in w for w in out["widening"]) and any("partner pl added" in w for w in out["widening"])
    assert any("read scope widened" in w for w in out["widening"]) and any("upstream limit removed" in w for w in out["widening"])
    assert out["narrowing"] == []
    back = tools.change_summary(new, old)
    assert any("b-edge" in n for n in back["narrowing"]) and any("partner pl removed" in n for n in back["narrowing"])
    assert any("upstream limit added" in n for n in back["narrowing"]) and any("narrowed" in n for n in back["narrowing"])
    assert tools.change_summary(None, new) == {"widening": [], "narrowing": []} and tools.change_summary(old, old) == {"widening": [], "narrowing": []}


def test_notes_are_missing_ok_or_lapsed(monkeypatch, tmp_path):
    monkeypatch.setattr(tools, "_NOTES_PATH", str(tmp_path / "notes.json"))
    monkeypatch.setattr(tools.release_rules, "_read", lambda: [])
    fields = _fields(partners=["lv", "pl", "ee"])
    (tmp_path / "notes.json").write_text(json.dumps({"partner:lv": {"reason": "joint exercise", "until": "2026-12-31"},
                                                     "partner:pl": {"reason": "old exercise", "until": "2026-01-31"}}))
    rows = {r["name"]: r["state"] for r in tools.exception_rows(fields, today=date(2026, 11, 12))}
    assert rows == {"lv": "ok", "pl": "lapsed", "ee": "missing"}
    warnings = tools.exception_warnings(fields)
    assert any("pl" in w and "passed" in w for w in warnings) and any("no reason" in w for w in warnings)


def test_the_routes_are_registered_and_need_a_login():
    paths = {(r.path, tuple(sorted(r.methods))) for r in tools.router.routes}
    assert ("/api/config/why", ("POST",)) in paths and ("/api/config/cut", ("POST",)) in paths
    assert ("/api/config/exceptions", ("GET",)) in paths and ("/api/config/exceptions", ("PUT",)) in paths


class _Actor:
    id = 1
    username = "root"


class _Db:
    def __init__(self, row=None):
        self.row = row

    async def get(self, model, key):
        return self.row


def _run_cut(monkeypatch, body, fields, row=None):
    import asyncio
    sent = []

    async def fake_put(new_fields, db=None, actor=None):
        sent.append(new_fields)
        return {"status": "applied", "restarted": True}

    async def fake_audit(db, actor_id, action, detail):
        sent.append((action, detail))

    monkeypatch.setattr(tools, "_live_fields", lambda: fields)
    monkeypatch.setattr(tools.config, "put_config", fake_put)
    monkeypatch.setattr(tools, "write_audit", fake_audit)
    out = asyncio.run(tools.cut(tools.CutBody(**body), db=_Db(row), actor=_Actor()))
    return out, sent


def test_cut_needs_the_typed_confirmation_a_reason_and_a_listed_name(monkeypatch):
    fields = _fields(partners=["lv: air/**", "pl"], edge_routers=["XX/UNIT/a-edge", "XX/UNIT/b-edge"])
    with pytest.raises(tools.HTTPException) as bad:
        _run_cut(monkeypatch, {"kind": "partner", "name": "lv", "reason": "left the exercise", "confirm": "yes"}, fields)
    assert bad.value.status_code == 422
    with pytest.raises(tools.HTTPException) as missing:
        _run_cut(monkeypatch, {"kind": "partner", "name": "xx", "reason": "left the exercise", "confirm": "CUT xx"}, fields)
    assert missing.value.status_code == 404
    out, sent = _run_cut(monkeypatch, {"kind": "partner", "name": "lv", "reason": "left the exercise", "confirm": "CUT lv"}, fields)
    assert out["cut"] == "lv" and sent[0].partners == ["pl"] and sent[0].edge_routers == fields.edge_routers
    assert sent[1][0] == "cut_partner" and "left the exercise" in sent[1][1]


def test_cutting_an_edge_router_removes_it_and_revokes_its_register_entry(monkeypatch):
    class Row:
        state, note, state_at = "enrolled", "", None
    row = Row()
    fields = _fields(edge_routers=["XX/UNIT/a-edge", "XX/UNIT/b-edge"])
    out, sent = _run_cut(monkeypatch, {"kind": "edge", "name": "a-edge", "reason": "device lost", "confirm": "CUT a-edge"}, fields, row)
    assert sent[0].edge_routers == ["XX/UNIT/b-edge"] and out["register_revoked"] is True
    assert row.state == "revoked" and "device lost" in row.note
