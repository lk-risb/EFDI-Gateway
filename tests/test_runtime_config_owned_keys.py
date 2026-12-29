"""The Runtime Control page must not write the keys that the Zenoh Config page owns (the router and the services would disagree)."""
import asyncio
import os
import pathlib
import sys
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import control  # noqa: E402


def test_owned_keys_are_dropped_and_reported(monkeypatch):
    sent = {}

    async def fake(path, method="GET", body=None):
        sent.update(body or {})
        return {"ok": True, "updated": sorted(body["values"])}

    async def audit(*a, **k):
        return None

    monkeypatch.setattr(control, "_control_async", fake)
    monkeypatch.setattr(control, "write_audit", audit)
    body = SimpleNamespace(values={"TAK_HOST": "tak", "PARTNER_NAMESPACE": "x", "NAMESPACE_PREFIX": "y", "ZENOH_LOCAL_ENDPOINT": "tcp/1:2", "DATA_NAMESPACE_PREFIX": "z"})
    out = asyncio.run(control.update_runtime_config(body, db=None, actor=SimpleNamespace(id=1)))
    assert sent["values"] == {"TAK_HOST": "tak"}
    assert out["ignored"] == ["DATA_NAMESPACE_PREFIX", "NAMESPACE_PREFIX", "PARTNER_NAMESPACE", "ZENOH_LOCAL_ENDPOINT"]


def test_other_keys_pass_untouched(monkeypatch):
    async def fake(path, method="GET", body=None):
        return {"ok": True, "updated": sorted(body["values"])}

    async def audit(*a, **k):
        return None

    monkeypatch.setattr(control, "_control_async", fake)
    monkeypatch.setattr(control, "write_audit", audit)
    out = asyncio.run(control.update_runtime_config(SimpleNamespace(values={"TAK_HOST": "t"}), db=None, actor=SimpleNamespace(id=1)))
    assert "ignored" not in out
