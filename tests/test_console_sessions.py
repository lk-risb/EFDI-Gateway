"""Sign-in and sessions of the console, over HTTP on a real PostgreSQL: the lockout under parallel guesses, the end of a session, two tabs, and
what a refused sign-in answers."""
import asyncio
import json
import os
import pathlib
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in (("ZENOH_ADMIN_DB_USER", "test"), ("ZENOH_ADMIN_DB_PASSWORD", "test"), ("ZENOH_ADMIN_SECRET_KEY", "test-secret"), ("PARTNER_NAMESPACE", "hq")):
    os.environ.setdefault(key, value)

from fastapi import FastAPI  # noqa: E402
from sqlalchemy import delete, select, text  # noqa: E402

from api import admin_users, auth, deps, oidc  # noqa: E402
from api.db import SessionLocal, engine  # noqa: E402
from api.models import AdminUser, AuditLog, Base, RefreshToken  # noqa: E402

needs_db = pytest.mark.skipif(os.environ.get("EFDI_TEST_POSTGRES") != "1", reason="set EFDI_TEST_POSTGRES=1 with a disposable PostgreSQL instance")
PASSWORD = "right-password-123"
HASH = deps.pwd_ctx.hash(PASSWORD)

app = FastAPI()
for router in (auth.router, admin_users.router, oidc.router):
    app.include_router(router)


class Clock(datetime):
    """auth's own clock, so a test can let days pass between two renewals."""
    ahead = timedelta()

    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + cls.ahead


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    Clock.ahead = timedelta()
    monkeypatch.setattr(auth, "datetime", Clock)
    deps._HITS.clear()
    return Clock


def run(scenario):
    """One event loop per test, a fresh account prefix, and nothing of it left behind."""
    async def go():
        await engine.dispose()
        tag = "s" + uuid4().hex[:8]
        from api.main import ensure_columns       # here, not at the top: importing api.main fixes module paths that other tests set first
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
            await ensure_columns(connection)
        try:
            return await scenario(tag)
        finally:
            async with SessionLocal() as db:
                ids = list((await db.execute(select(AdminUser.id).where(AdminUser.username.like(f"{tag}%")))).scalars())
                for model in (RefreshToken, AuditLog):
                    await db.execute(delete(model).where(model.user_id.in_(ids)))
                await db.execute(delete(AdminUser).where(AdminUser.id.in_(ids)))
                await db.commit()
            await engine.dispose()
    return asyncio.run(go())


async def add_user(name, **fields):
    async with SessionLocal() as db:
        user = AdminUser(**{"username": name, "password_hash": HASH, "role": "superadmin", **fields})
        db.add(user)
        await db.commit()
        return user


async def get_user(name):
    async with SessionLocal() as db:
        return (await db.execute(select(AdminUser).where(AdminUser.username == name))).scalar_one()


async def call(method, path, *, cookie=None, access=None, **kwargs):
    headers = {}
    if cookie:
        headers["Cookie"] = f"refresh_token={cookie}"
    if access:
        headers["Authorization"] = f"Bearer {access}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://console.example.org") as client:
        return await client.request(method, path, headers=headers, **kwargs)


async def login(name, password=PASSWORD):
    return await call("POST", "/auth/login", json={"username": name, "password": password})


async def renew(cookie):
    return await call("POST", "/auth/refresh", cookie=cookie)


def access_of(response):
    return response.json()["access_token"]


# ---- F18: every wrong password counts -----------------------------------------------------------------------------------------------

@needs_db
def test_parallel_wrong_passwords_all_count():
    async def scenario(tag):
        await add_user(tag)
        four = await asyncio.gather(*(login(tag, "wrong") for _ in range(4)))
        return four, (await get_user(tag)).failed_logins
    four, counted = run(scenario)
    assert [r.status_code for r in four] == [401] * 4 and counted == 4


@needs_db
def test_parallel_guesses_past_the_limit_are_not_checked(monkeypatch):
    checked = []
    real = deps.pwd_ctx.verify
    monkeypatch.setattr(auth.pwd_ctx, "verify", lambda password, hashed: (checked.append(hashed), real(password, hashed))[1])

    async def scenario(tag):
        await add_user(tag)
        await asyncio.gather(*(login(tag, f"wrong-{n}") for n in range(14)))
        guesses = checked.count(HASH)
        return guesses, (await login(tag)).status_code, (await get_user(tag)).locked_until
    guesses, right_after, locked_until = run(scenario)
    assert guesses == auth.LOCKOUT_ATTEMPTS            # the other nine never reached the real hash
    assert right_after == 401 and locked_until is not None


@needs_db
def test_a_locked_account_an_unknown_name_and_a_wrong_password_answer_the_same(monkeypatch):
    async def scenario(tag):
        await add_user(tag)
        wrong = await login(tag, "wrong")
        for _ in range(auth.LOCKOUT_ATTEMPTS):
            await login(tag, "wrong")
        locked = await login(tag)
        unknown = await login(f"{tag}-nobody", "wrong")
        Clock.ahead = timedelta(minutes=auth.LOCKOUT_MINUTES + 1)
        return wrong, locked, unknown, (await login(tag)).status_code
    wrong, locked, unknown, later = run(scenario)
    assert {(r.status_code, r.text) for r in (wrong, locked, unknown)} == {(401, wrong.text)}
    assert later == 200


PASSWORD_CHECKS = {
    "shell": ("/auth/shell-elevate", lambda p, tag: {"password": p}),
    "password": ("/api/admin-users/me/change-password", lambda p, tag: {"current_password": p, "new_password": "another-password-1"}),
    "username": ("/api/admin-users/me/change-username", lambda p, tag: {"current_password": p, "new_username": f"{tag}-renamed"}),
}


@needs_db
@pytest.mark.parametrize("which", PASSWORD_CHECKS)
def test_every_other_password_check_has_the_same_limit(which):
    path, body = PASSWORD_CHECKS[which]

    async def scenario(tag):
        await add_user(tag)
        access = access_of(await login(tag))
        wrong = await asyncio.gather(*(call("POST", path, access=access, json=body("wrong", tag)) for _ in range(auth.LOCKOUT_ATTEMPTS)))
        right = await call("POST", path, access=access, json=body(PASSWORD, tag))
        return wrong, right, (await login(tag)).status_code
    wrong, right, sign_in = run(scenario)
    # 400, not 401: the console answers a 401 by renewing and sending the request again, which would count a typing error twice
    assert {(r.status_code, r.text) for r in [*wrong, right]} == {(400, right.text)}
    assert sign_in == 401


@needs_db
def test_a_password_reset_by_a_superadmin_unlocks_the_account():
    async def scenario(tag):
        await add_user(f"{tag}-boss")
        locked = await add_user(tag, role="admin")
        access = access_of(await login(f"{tag}-boss"))
        for _ in range(auth.LOCKOUT_ATTEMPTS):
            await login(tag, "wrong")
        await call("PATCH", f"/api/admin-users/{locked.id}", access=access, json={"password": "a-new-password-1"})
        return (await login(tag, "a-new-password-1")).status_code
    assert run(scenario) == 200


@needs_db
def test_a_password_changed_on_another_gateway_unlocks_the_account():
    from api import gateway_sync

    async def scenario(tag):
        await add_user(tag)
        for _ in range(auth.LOCKOUT_ATTEMPTS):
            await login(tag, "wrong")
        async with SessionLocal() as db:                  # not committed: apply_users deactivates every account it is not given
            await gateway_sync.apply_users(db, [{"username": tag, "password_hash": deps.pwd_ctx.hash("a-new-password-1"), "role": "superadmin"}])
            row = (await db.execute(select(AdminUser).where(AdminUser.username == tag))).scalar_one()
            state = row.failed_logins, row.locked_until
            await db.rollback()
        return state
    assert run(scenario) == (0, None)


# ---- F19: a session ends ------------------------------------------------------------------------------------------------------------

@needs_db
def test_a_session_ends_however_often_it_is_renewed():
    async def scenario(tag):
        await add_user(tag)
        cookie = (await login(tag)).cookies["refresh_token"]
        days = 0
        while days < 90:
            days += 6
            Clock.ahead = timedelta(days=days)
            response = await renew(cookie)
            if response.status_code != 200:
                return days, response.status_code, None
            cookie = response.cookies["refresh_token"]
        return days, 200, response.headers["set-cookie"]
    days, status, _ = run(scenario)
    assert status == 401 and days <= auth.SESSION_MAX_DAYS + 6


@needs_db
def test_the_last_cookie_of_a_session_does_not_outlive_it():
    async def scenario(tag):
        await add_user(tag)
        cookie = (await login(tag)).cookies["refresh_token"]
        for day in (6, 12, 18, 24, 29):
            Clock.ahead = timedelta(days=day)
            response = await renew(cookie)
            cookie = response.cookies["refresh_token"]
        return response.headers["set-cookie"]
    header = run(scenario)
    max_age = int(header.split("Max-Age=")[1].split(";")[0])
    assert 0 < max_age <= 86400 + 60


@needs_db
def test_a_deactivated_user_loses_the_session_at_the_next_renewal():
    async def scenario(tag):
        user = await add_user(tag)
        cookie = (await login(tag)).cookies["refresh_token"]
        async with SessionLocal() as db:
            (await db.get(AdminUser, user.id)).is_active = False
            await db.commit()
        return (await renew(cookie)).status_code
    assert run(scenario) == 401


@needs_db
def test_expired_refresh_tokens_are_removed():
    async def scenario(tag):
        user = await add_user(tag)
        async with SessionLocal() as db:
            for name, hours in (("old", -1), ("live", 1)):
                db.add(RefreshToken(user_id=user.id, token_hash=f"{tag}-{name}", expires_at=datetime.now(timezone.utc) + timedelta(hours=hours)))
            await db.commit()
            await auth.prune_refresh_tokens(db)
            return list((await db.execute(select(RefreshToken.token_hash).where(RefreshToken.user_id == user.id))).scalars())
    assert [h.rsplit("-", 1)[1] for h in run(scenario)] == ["live"]


def test_the_daily_prune_removes_expired_refresh_tokens():
    import inspect
    from api import main
    assert "prune_refresh_tokens" in inspect.getsource(main.run_audit_prune)


@needs_db
def test_an_upgraded_database_gets_the_new_columns_and_old_sessions_still_renew():
    from api.main import ensure_columns

    async def scenario(tag):
        await add_user(tag)
        cookie = (await login(tag)).cookies["refresh_token"]
        new = ["session_started_at", "replaced_at", "idp_refresh_token"]       # named here: a column missing from ADDED_COLUMNS must fail
        async with engine.begin() as connection:
            for column in new:
                await connection.execute(text(f"ALTER TABLE refresh_tokens DROP COLUMN {column}"))
            await ensure_columns(connection)
        return (await renew(cookie)).status_code
    assert run(scenario) == 200


# ---- F19: the identity provider -----------------------------------------------------------------------------------------------------

class FakeIdp:
    """A discovery document and a token endpoint; authlib talks to it for real."""

    def __init__(self):
        self.answer: tuple[int, dict] = (200, {})
        self.seen: list[dict] = []
        idp = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._send(200, {"issuer": idp.url, "token_endpoint": f"{idp.url}/token", "authorization_endpoint": f"{idp.url}/authorize"})

            def do_POST(self):
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                idp.seen.append({k: v[0] for k, v in form.items()})
                self._send(*idp.answer)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def use_idp(monkeypatch, url):
    oauth = oidc.OAuth()
    oauth.register(name="idp", client_id="console", client_secret="s3cret", server_metadata_url=f"{url}/.well-known/openid-configuration")
    monkeypatch.setattr(oidc, "oauth", oauth)
    monkeypatch.setattr(oidc, "OIDC_ENABLED", True)
    return oauth


@pytest.fixture
def idp(monkeypatch):
    fake = FakeIdp()
    use_idp(monkeypatch, fake.url)
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


async def sso_login(tag, monkeypatch, refresh_token="idp-refresh-1"):
    async def authorize_access_token(request):
        token = {"userinfo": {"sub": f"sub-{tag}", "preferred_username": tag}}
        return {**token, "refresh_token": refresh_token} if refresh_token else token

    async def userinfo(token):
        return {"sub": f"sub-{tag}"}
    monkeypatch.setattr(oidc.oauth.idp, "authorize_access_token", authorize_access_token, raising=False)
    monkeypatch.setattr(oidc.oauth.idp, "userinfo", userinfo, raising=False)
    response = await call("GET", "/auth/oidc/callback")
    assert response.status_code == 303 and "error" not in response.headers["location"]
    return response.cookies["refresh_token"]


@needs_db
def test_a_user_refused_at_the_identity_provider_loses_the_session_at_the_next_renewal(monkeypatch, idp):
    async def scenario(tag):
        cookie = await sso_login(tag, monkeypatch)
        idp.answer = (400, {"error": "invalid_grant", "error_description": "user disabled"})
        refused = await renew(cookie)
        idp.answer = (200, {"access_token": "a", "token_type": "Bearer"})
        async with SessionLocal() as db:
            user = await get_user(tag)
            actions = list((await db.execute(select(AuditLog.action).where(AuditLog.user_id == user.id))).scalars())
        return refused.status_code, (await renew(cookie)).status_code, sorted(actions)
    assert run(scenario) == (401, 401, ["login_oidc", "session_ended_by_sso"])
    assert idp.seen[0]["grant_type"] == "refresh_token" and idp.seen[0]["refresh_token"] == "idp-refresh-1"


@needs_db
def test_the_provider_token_is_kept_sealed_and_follows_its_rotation(monkeypatch, idp):
    async def scenario(tag):
        cookie = await sso_login(tag, monkeypatch)
        async with SessionLocal() as db:
            stored = str((await db.execute(text("SELECT * FROM refresh_tokens"))).all())
        idp.answer = (200, {"access_token": "a", "token_type": "Bearer", "refresh_token": "idp-refresh-2"})
        second = await renew(cookie)
        idp.answer = (200, {"access_token": "a", "token_type": "Bearer"})       # a provider that does not rotate
        third = await renew(second.cookies["refresh_token"])
        fourth = await renew(third.cookies["refresh_token"])
        return stored, [second.status_code, third.status_code, fourth.status_code]
    stored, statuses = run(scenario)
    assert "idp-refresh-1" not in stored and statuses == [200, 200, 200]
    assert [s["refresh_token"] for s in idp.seen] == ["idp-refresh-1", "idp-refresh-2", "idp-refresh-2"]


@needs_db
@pytest.mark.parametrize("answer", [(503, {}), None])
def test_a_provider_that_cannot_answer_does_not_sign_people_out(monkeypatch, idp, answer):
    async def scenario(tag):
        cookie = await sso_login(tag, monkeypatch)
        if answer is None:
            idp.server.shutdown()
            idp.server.server_close()
            use_idp(monkeypatch, idp.url)
        else:
            idp.answer = answer
        return (await renew(cookie)).status_code
    assert run(scenario) == 200


@needs_db
def test_a_single_sign_on_session_the_provider_cannot_be_asked_about_is_short(monkeypatch, idp):
    async def scenario(tag):
        cookie = await sso_login(tag, monkeypatch, refresh_token=None)
        early = await renew(cookie)
        Clock.ahead = timedelta(hours=auth.SSO_UNCHECKED_MAX_HOURS, minutes=1)
        return early.status_code, (await renew(early.cookies["refresh_token"])).status_code
    assert run(scenario) == (200, 401)


@needs_db
def test_switching_single_sign_on_off_ends_its_sessions(monkeypatch, idp):
    async def scenario(tag):
        cookie = await sso_login(tag, monkeypatch)
        monkeypatch.setattr(oidc, "OIDC_ENABLED", False)
        return (await renew(cookie)).status_code
    assert run(scenario) == 401


# ---- F20: two tabs ------------------------------------------------------------------------------------------------------------------

@needs_db
def test_two_tabs_that_renew_at_once_both_stay_signed_in(monkeypatch, idp):
    async def scenario(tag):
        cookie = await sso_login(tag, monkeypatch)
        idp.answer = (200, {"access_token": "a", "token_type": "Bearer", "refresh_token": "idp-refresh-2"})
        both = await asyncio.gather(renew(cookie), renew(cookie))
        winner = next(r for r in both if "set-cookie" in r.headers)
        return both, (await renew(winner.cookies["refresh_token"])).status_code
    both, after = run(scenario)
    assert [r.status_code for r in both] == [200, 200] and all(access_of(r) for r in both)
    assert sum("set-cookie" in r.headers for r in both) == 1 and after == 200
    assert len(idp.seen) == 2                       # the second tab does not spend the provider's token again


@needs_db
def test_a_used_refresh_token_is_dead_after_a_few_seconds():
    async def scenario(tag):
        await add_user(tag)
        cookie = (await login(tag)).cookies["refresh_token"]
        await renew(cookie)
        Clock.ahead = timedelta(seconds=auth.REUSE_GRACE_SECONDS + 1)
        return (await renew(cookie)).status_code
    assert run(scenario) == 401


@needs_db
def test_a_used_refresh_token_stays_dead_after_a_rollback():
    """Older code knows only `revoked` and `expires_at`: the used row itself has to run out."""
    async def scenario(tag):
        user = await add_user(tag)
        await renew((await login(tag)).cookies["refresh_token"])
        async with SessionLocal() as db:
            return sorted((await db.execute(select(RefreshToken.expires_at).where(RefreshToken.user_id == user.id))).scalars())
    used, live = run(scenario)
    assert used <= datetime.now(timezone.utc) + timedelta(seconds=auth.REUSE_GRACE_SECONDS) < live


@needs_db
@pytest.mark.parametrize("ended_by", ["logout", "password"])
def test_a_used_refresh_token_gets_nothing_once_the_session_is_ended(ended_by):
    async def scenario(tag):
        await add_user(tag)
        first = await login(tag)
        cookie = first.cookies["refresh_token"]
        successor = (await renew(cookie)).cookies["refresh_token"]
        if ended_by == "logout":
            await call("POST", "/auth/logout", cookie=successor)
        else:
            await call("POST", "/api/admin-users/me/change-password", access=access_of(first),
                       json={"current_password": PASSWORD, "new_password": "another-password-1"})
        return (await renew(cookie)).status_code, (await renew(successor)).status_code
    assert run(scenario) == (401, 401)


# ---- F21: a refused single sign-on goes back to the login page ----------------------------------------------------------------------

def location(path="/auth/oidc/callback"):
    response = asyncio.run(call("GET", path))
    assert response.status_code == 303, response.text
    return response.headers["location"]


@pytest.mark.parametrize("path", ["/auth/oidc/login", "/auth/oidc/callback"])
def test_single_sign_on_that_is_not_set_up_goes_to_the_login_page(monkeypatch, path):
    monkeypatch.setattr(oidc, "OIDC_ENABLED", False)
    assert location(path) == "/login?error=provider"


def test_a_provider_that_cannot_be_reached_goes_to_the_login_page(monkeypatch):
    use_idp(monkeypatch, "http://127.0.0.1:9")
    assert location("/auth/oidc/login") == "/login?error=provider"


@pytest.mark.parametrize("error,code", [(oidc.OAuthError("access_denied"), "oidc"), (httpx.ConnectError("down"), "provider"),
                                        (ValueError("bad id token"), "oidc")])
def test_a_failed_token_exchange_goes_to_the_login_page(monkeypatch, error, code):
    use_idp(monkeypatch, "http://127.0.0.1:9")

    async def fail(request):
        raise error
    monkeypatch.setattr(oidc.oauth.idp, "authorize_access_token", fail, raising=False)
    assert location() == f"/login?error={code}"


def test_a_token_without_a_subject_goes_to_the_login_page(monkeypatch):
    use_idp(monkeypatch, "http://127.0.0.1:9")

    async def token(request):
        return {"userinfo": {}}

    async def userinfo(token):
        return {}
    monkeypatch.setattr(oidc.oauth.idp, "authorize_access_token", token, raising=False)
    monkeypatch.setattr(oidc.oauth.idp, "userinfo", userinfo, raising=False)
    assert location() == "/login?error=oidc"


@needs_db
def test_a_disabled_single_sign_on_account_goes_to_the_login_page(monkeypatch, idp):
    async def scenario(tag):
        await add_user(tag, auth_provider="oidc", oidc_subject=f"sub-{tag}", is_active=False)

        async def token(request):
            return {"userinfo": {"sub": f"sub-{tag}"}}

        async def userinfo(token):
            return {"sub": f"sub-{tag}"}
        monkeypatch.setattr(oidc.oauth.idp, "authorize_access_token", token, raising=False)
        monkeypatch.setattr(oidc.oauth.idp, "userinfo", userinfo, raising=False)
        response = await call("GET", "/auth/oidc/callback")
        return response.status_code, response.headers.get("location"), "set-cookie" in response.headers
    assert run(scenario) == (303, "/login?error=disabled", False)
