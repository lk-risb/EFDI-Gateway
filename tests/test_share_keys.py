"""Shared keys: `pod-partner-share` lets a partner's router subscribe to and receive what this pod publishes on listed keys (api/router_config.py share_keys)."""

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


def _fields(**extra) -> router_config.ConfigFields:
    values = dict(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile="efdi",
                  partner_namespace="gateway1", inbound_namespace="XX/CMD", namespace_prefix="XX/ORG",
                  publish_prefix="XX/ORG", verify_name_on_connect=False, plugins_loading_enabled=False, trusted_peers=["zenoh1.nb.example.org"])
    values.update(extra)
    return router_config.ConfigFields(**values)


def _render(monkeypatch, **extra) -> str:
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    return router_config.render(_fields(**extra))


def test_nothing_shared_by_default(monkeypatch):
    acl = json5.loads(_render(monkeypatch))["access_control"]
    assert not [r for r in acl["rules"] if r["id"] == "pod-partner-share"]


def test_a_shared_key_allows_put_delete_and_subscribe_both_ways_for_upstreams_and_local_clients(monkeypatch):
    acl = json5.loads(_render(monkeypatch, share_keys=["from/xa/**"]))["access_control"]
    rule = next(r for r in acl["rules"] if r["id"] == "pod-partner-share")
    assert rule["messages"] == ["put", "delete", "declare_subscriber"] and sorted(rule["flows"]) == ["egress", "ingress"]
    assert rule["permission"] == "allow" and rule["key_exprs"] == ["from/xa/**"]
    by_subject = {tuple(p["subjects"]): p["rules"] for p in acl["policies"]}
    assert "pod-partner-share" in by_subject[("trusted-peers",)] and by_subject[("local-tcp",)].count("pod-partner-share") >= 1


def test_the_extract_round_trip_keeps_the_keys(monkeypatch):
    rendered = _render(monkeypatch, share_keys=["from/xa/**", "from/xa2/partner-cot/v1"])
    assert router_config.extract(rendered).share_keys == ["from/xa/**", "from/xa2/partner-cot/v1"]


@pytest.mark.parametrize("bad", ["**", "@/**", "raw/x", "ctl/x/**", "_meta/x", "a b", "/from/xa", "from/*/x"])
def test_unsafe_keys_are_refused(bad):
    with pytest.raises(ValueError):
        _fields(share_keys=[bad])


def test_the_data_root_cannot_be_shared(monkeypatch):
    with pytest.raises(ValueError):
        _render(monkeypatch, share_keys=["XX/ORG/gateway1/air/**"])
