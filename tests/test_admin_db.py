"""PostgreSQL schema and UTC persistence regression tests for zenoh-admin."""

import asyncio
import os
import pathlib
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api.db import DATABASE_URL, SessionLocal, engine  # noqa: E402
from api.models import AdminUser, Base, RefreshToken, UTCDateTime  # noqa: E402


def test_admin_database_url_uses_asyncpg_and_preserves_password_characters():
    assert DATABASE_URL.drivername == "postgresql+asyncpg"
    assert DATABASE_URL.database == "admin"
    assert DATABASE_URL.password == os.environ["ZENOH_ADMIN_DB_PASSWORD"]


def test_every_admin_table_compiles_for_postgres():
    dialect = postgresql.dialect()
    statements = [
        str(CreateTable(table).compile(dialect=dialect))
        for table in Base.metadata.sorted_tables
    ]

    assert len(statements) == 25          # terminal_assets, terminal_zones and acl_revisions left the model with their pages (old databases keep them)
    assert "TEXT" in "\n".join(statements)
    assert 'COLLATE "C"' in "\n".join(statements)


def test_utc_datetime_round_trip_restores_timezone_awareness():
    datatype = UTCDateTime()
    eastern = timezone(timedelta(hours=3))
    source = datetime(2026, 7, 21, 15, 30, tzinfo=eastern)

    stored = datatype.process_bind_param(source, None)
    restored = datatype.process_result_value(stored, None)

    assert stored == datetime(2026, 7, 21, 12, 30)
    assert restored == datetime(2026, 7, 21, 12, 30, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="timezone"):
        datatype.process_bind_param(datetime(2026, 7, 21, 12, 30), None)


def test_live_postgres_creates_the_complete_schema():
    if os.environ.get("EFDI_TEST_POSTGRES") != "1":
        pytest.skip("set EFDI_TEST_POSTGRES=1 with a disposable PostgreSQL instance")

    async def verify():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with SessionLocal() as session:
            user = AdminUser(
                username=f"postgres-test-{uuid4()}",
                password_hash="test-only",
                role="readonly",
            )
            session.add(user)
            await session.flush()
            session.add(
                RefreshToken(
                    user_id=user.id,
                    token_hash=uuid4().hex,
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                )
            )
            await session.commit()
            await session.refresh(user)
            assert user.created_at.tzinfo == timezone.utc
        async with engine.connect() as connection:
            names = await connection.run_sync(
                lambda sync: set(sync.dialect.get_table_names(sync))
            )
        await engine.dispose()
        assert names == set(Base.metadata.tables)

    asyncio.run(verify())


def test_every_listed_added_column_exists_on_its_model_and_the_ddl_is_additive():
    from api.main import ADDED_COLUMNS
    for table, column, ddl in ADDED_COLUMNS:
        assert column in Base.metadata.tables[table].c, f"{table}.{column} is listed for upgrade but is not on the model"
        assert "DEFAULT" in ddl.upper() or "NULL" in ddl.upper() and "NOT NULL" not in ddl.upper()     # an existing row must get a value


def test_the_first_account_is_made_once_and_a_deactivated_account_loses_its_sessions(monkeypatch):
    """A deleted or renamed first account came back with the install password at the next restart."""
    if os.environ.get("EFDI_TEST_POSTGRES") != "1":
        pytest.skip("set EFDI_TEST_POSTGRES=1 with a disposable PostgreSQL instance")
    from types import SimpleNamespace
    from fastapi import HTTPException
    from sqlalchemy import delete, func, select
    from api import admin_users, auth, deps
    monkeypatch.setenv("ZENOH_ADMIN_FIRST_USER", "first")
    monkeypatch.setenv("ZENOH_ADMIN_FIRST_PASS", "install-pass-12345")

    async def run():
        await engine.dispose()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with SessionLocal() as db:
            await db.execute(delete(RefreshToken))
            await db.execute(delete(AdminUser))
            await db.commit()
        await auth._ensure_first_user()
        async with SessionLocal() as db:
            user = (await db.execute(select(AdminUser))).scalar_one()
            made, user.username = user.username, "renamed"
            other = AdminUser(username="other", password_hash=user.password_hash, role="admin")
            db.add(other)
            await db.flush()
            db.add(RefreshToken(user_id=other.id, token_hash="t1", expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
            await db.commit()
            await admin_users.patch_user(other.id, admin_users.PatchUserRequest(is_active=False), db=db, actor=user)
            revoked = (await db.execute(select(RefreshToken.revoked))).scalar_one()
        await auth._ensure_first_user()
        async with SessionLocal() as db:
            names = sorted((await db.execute(select(AdminUser.username))).scalars())
            deps._HITS.clear()
            request, codes = SimpleNamespace(client=SimpleNamespace(host="192.0.2.9")), []
            for _ in range(21):
                try:
                    await auth.login(auth.LoginRequest(username="nobody", password="x"), request, None, db=db)
                except HTTPException as exc:
                    codes.append(exc.status_code)
            await db.execute(delete(RefreshToken))
            left = (await db.execute(select(func.count()).select_from(AdminUser))).scalar_one()
            await db.commit()
        await engine.dispose()
        return made, names, revoked, codes, left
    made, names, revoked, codes, left = asyncio.run(run())
    assert made == "first" and names == ["other", "renamed"] and left == 2 and revoked is True
    assert codes == [401] * 20 + [429]
