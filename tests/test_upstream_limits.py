"""Upstream limits: what may not cross one trusted upstream router (api/router_access.py split_upstream_limit, edge_acl `upstream-*`)."""

import os
import pathlib
import sys

import json5
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in dict(ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq").items():
    os.environ.setdefault(key, value)

from api import router_access, router_config  # noqa: E402


def _fields(**extra) -> router_config.ConfigFields:
    values = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                  partner_namespace="gateway1", inbound_namespace="XX/CMD", namespace_prefix="XX/ORG",
                  publish_prefix="XX/ORG", verify_name_on_connect=False, plugins_loading_enabled=False, trusted_peers=["zenoh_up"])
    values.update(extra)
    return router_config.ConfigFields(**values)


def _acl(monkeypatch, **extra) -> dict:
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    return json5.loads(router_config.render(_fields(**extra)))["access_control"]


def test_no_limit_changes_nothing(monkeypatch):
    acl = _acl(monkeypatch)
    assert not [r for r in acl["rules"] if r["id"].startswith("upstream-")]
    assert not [s for s in acl["subjects"] if s["id"].startswith("upstream-")]


def test_a_limit_denies_each_direction_on_its_own_prefixes(monkeypatch):
    acl = _acl(monkeypatch, upstream_limits=["zenoh_up: out=raw/**, ctl/**; in=_meta/**"])
    rules = {r["id"]: r for r in acl["rules"]}
    out, inn = rules["upstream-zenoh-up-no-out"], rules["upstream-zenoh-up-no-in"]
    assert out["permission"] == inn["permission"] == "deny"
    assert out["flows"] == ["egress"] and inn["flows"] == ["ingress"]
    # each prefix also denies its @adv recovery cache: `**` never matches the verbatim @adv chunk
    assert out["key_exprs"] == ["XX/ORG/gateway1/raw/**", "XX/ORG/gateway1/raw/**/@adv/**", "XX/ORG/gateway1/ctl/**", "XX/ORG/gateway1/ctl/**/@adv/**"]
    assert inn["key_exprs"] == ["XX/ORG/gateway1/_meta/**", "XX/ORG/gateway1/_meta/**/@adv/**"]
    assert {"id": "upstream-zenoh-up", "cert_common_names": ["zenoh_up"], "link_protocols": ["tls", "quic"]} in acl["subjects"]


def test_a_limit_survives_a_read_back_of_the_rendered_config(monkeypatch):
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    line = "zenoh_up: out=raw/**, ctl/**; in=_meta/**"
    rendered = router_config.render(_fields(upstream_limits=[line]))
    assert router_config.extract(rendered).upstream_limits == [line]


def test_a_limit_that_could_cut_the_track_views_needs_confirmation():
    for prefix in ("**", "air/**", "raw/tracks/v1", "*/tracks/v1"):
        with pytest.raises(ValueError, match="track views"):
            _fields(upstream_limits=[f"zenoh_up: out={prefix}"])
    confirmed = _fields(upstream_limits=["zenoh_up: out=air/**; confirm-tracks"])
    assert confirmed.upstream_limits == ["zenoh_up: out=air/**; confirm-tracks"]


def test_bad_limits_are_refused():
    for bad in ("zenoh_up", "zenoh_up: sideways=raw/**", "zenoh_up: out=/raw/**", "zenoh_up: out=raw/../x", "bad name: out=raw/**"):
        with pytest.raises(ValueError):
            _fields(upstream_limits=[bad])
    with pytest.raises(ValueError, match="not in Trusted peers"):
        _fields(upstream_limits=["other_router: out=raw/**"])
    with pytest.raises(ValueError, match="unique"):
        _fields(upstream_limits=["zenoh_up: out=raw/**", "zenoh_up: in=raw/**"])


def test_dry_run_counts_the_keys_a_limit_would_stop_and_names_track_views():
    root = "XX/ORG/gateway1"
    keys = [f"{root}/raw/asterix/a", f"{root}/raw/cot", f"{root}/air/t1/tracks/v1", f"{root}/_meta/x"]
    fields = _fields(upstream_limits=["zenoh_up: out=raw/**"])
    (note,) = router_access.upstream_limit_effects(fields, keys)
    assert "2 of 4 keys" in note and "track views" not in note and "zenoh_up" in note
    (note,) = router_access.upstream_limit_effects(_fields(upstream_limits=["zenoh_up: in=air/**; confirm-tracks"]), keys)
    assert "1 of 4 keys" in note and "1 of them are track views: this cuts the partner feed" in note
    (note,) = router_access.upstream_limit_effects(fields, [])
    assert "says nothing" in note
    assert router_access.upstream_limit_effects(_fields(), keys) == []


def test_a_trusted_upstream_can_read_what_partners_publish_under_their_own_keys(monkeypatch):
    """Second hop: strict mode used to leave an upstream router only the data root, so `pl/...` never reached the gateway (2026-11-10)."""
    acl = _acl(monkeypatch)
    rules = {r["id"]: r for r in acl["rules"]}
    assert rules["pod-upstream-read"]["flows"] == ["ingress"] and "**" in rules["pod-upstream-read"]["key_exprs"]
    assert rules["pod-upstream-read-out"]["flows"] == ["egress"]
    assert not {"put", "delete"} & set(rules["pod-upstream-read-out"]["messages"])      # nothing is published upstream outside the data root
    assert not any(k.startswith("@") for k in rules["pod-upstream-read"]["key_exprs"])  # admin space stays out
    policy = next(p for p in acl["policies"] if "pod-upstream-read" in p["rules"])
    assert policy["subjects"] == ["trusted-peers"]


def test_no_upstream_read_without_strict_mode(monkeypatch):
    acl = _acl(monkeypatch, trusted_peers=[])
    assert "pod-upstream-read" not in {r["id"] for r in acl["rules"]}
