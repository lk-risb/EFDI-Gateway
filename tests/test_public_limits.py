"""Public (no-login) routes are rate limited; audit rows older than the retention are pruned."""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
from fastapi import HTTPException  # noqa: E402

from api import deps  # noqa: E402


def _req(host):
    return SimpleNamespace(client=SimpleNamespace(host=host))


def test_rate_limit_per_client():
    deps._HITS.clear()
    for _ in range(3):
        deps.rate_limit(_req("1.1.1.1"), "t", 3)
    with pytest.raises(HTTPException) as e:
        deps.rate_limit(_req("1.1.1.1"), "t", 3)
    assert e.value.status_code == 429
    deps.rate_limit(_req("2.2.2.2"), "t", 3)      # another client is not affected


def test_a_client_on_the_gateway_itself_can_log_in():
    """Its address is None (127.0.0.1 is the trusted proxy itself): each login through an SSH tunnel gave 500."""
    deps._HITS.clear()
    for _ in range(3):
        deps.rate_limit(_req(None), "t", 3)
    with pytest.raises(HTTPException):
        deps.rate_limit(_req(None), "t", 3)


def test_rate_limit_table_bounded(monkeypatch):
    deps._HITS.clear()
    monkeypatch.setattr(deps, "_HITS_MAX", 5)
    for i in range(50):
        deps.rate_limit(_req(f"10.0.0.{i}"), "t", 3)
    assert len(deps._HITS) <= 5


def test_prune_audit_deletes_only_older_than_the_window():
    class Db:
        sql = None

        async def execute(self, stmt):
            self.sql = stmt
            return SimpleNamespace(rowcount=7)

        async def commit(self):
            pass

    db = Db()
    assert asyncio.run(deps.prune_audit(db, 0)) == 0 and db.sql is None     # 0 keeps everything
    assert asyncio.run(deps.prune_audit(db, 365)) == 7
    assert "audit_log.timestamp <" in str(db.sql)


def test_stream_slots_cap_per_user_and_release():
    deps._STREAMS.clear()
    assert all(deps.acquire_stream("logs:u1", 2) for _ in range(2))
    assert not deps.acquire_stream("logs:u1", 2)       # third refused
    assert deps.acquire_stream("logs:u2", 2)           # another user has its own budget
    deps.release_stream("logs:u1")
    assert deps.acquire_stream("logs:u1", 2)           # a freed slot is reusable
    for _ in range(3):
        deps.release_stream("logs:u1")                 # extra releases never go negative
    assert "logs:u1" not in deps._STREAMS


def test_ipv6_sources_are_keyed_by_their_64():
    deps._HITS.clear()
    for i in range(3):
        deps.rate_limit(_req(f"2001:db8:1:2::{i + 1}"), "t", 3)
    with pytest.raises(HTTPException):
        deps.rate_limit(_req("2001:db8:1:2:ffff::9"), "t", 3)      # same /64
    deps.rate_limit(_req("2001:db8:1:3::1"), "t", 3)                # another /64
