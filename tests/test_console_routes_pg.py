"""Every GET route of the console, signed in as superadmin, on a real PostgreSQL: none may fail with a 500 (audit row M39: only the schema was
checked on PostgreSQL, not the queries of the routes)."""
import asyncio
import json
import os
import pathlib
import re
import subprocess
import sys
from uuid import uuid4

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEAD = "127.0.0.1:9"                      # nothing listens: the probe must never reach a control agent or router that runs on this machine


@pytest.mark.skipif(os.environ.get("EFDI_TEST_POSTGRES") != "1", reason="set EFDI_TEST_POSTGRES=1 with a disposable PostgreSQL instance")
def test_no_get_route_of_the_console_answers_500(tmp_path):
    state = {name: str(tmp_path / name.lower()) for name in (
        "EFDI_ALLOWED_SIGNERS_PATH", "EFDI_CERT_DIR", "EFDI_CRL_PATH", "EFDI_DEPLOY_CRED_PATH", "EFDI_ENDPOINT_LIST_DIR", "EFDI_ENV_FILE",
        "EFDI_FLEET_ALERTS_PATH", "EFDI_GATEWAY_SYNC_PATH", "EFDI_LINK_SECRET_PATH", "EFDI_RADAR_DIR", "EFDI_RELEASE_DIR",
        "EFDI_RELEASE_WANTED_PATH", "EFDI_RUNTIME_LOG_DIR", "EFDI_SITAWARE_NVG_IMPORT_PATH", "EFDI_STATS_DIR", "EFDI_TAK_PACKAGE_DIR",
        "MEDIAMTX_CONFIG_PATH", "MEDIAMTX_RECORDINGS_DIR", "POD_STATE_DIR", "ZENOH_CONFIG_PATH", "DATA_NAMESPACE_PREFIX_FILE", "NAMESPACE_PREFIX_FILE")}
    env = {**os.environ, **state, "PYTHONPATH": os.pathsep.join(sys.path), "EFDI_CONTROL_URL": f"http://{DEAD}", "MEDIAMTX_API_URL": f"http://{DEAD}",
           "ZENOH_LOCAL_ENDPOINT": f"tcp/{DEAD}", "EFDI_FLEET_MOCK": "0"}
    done = subprocess.run([sys.executable, __file__], env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr[-4000:]
    answers = json.loads(done.stdout.split("ANSWERS ", 1)[1].splitlines()[0])      # the app logs to stdout too
    assert len(answers) > 50 and "/api/audit-log" in answers
    broken = {path: status for path, status in answers.items() if status == 500 or not isinstance(status, int)}
    assert not broken, f"{broken}\n{done.stderr[-4000:]}"
    # 401, 403 or 422 would mean the handler never ran, so the sweep proved nothing about it
    assert not {path: status for path, status in answers.items() if status in (401, 403, 422)}


async def probe() -> dict:
    import httpx
    from sqlalchemy import delete
    from api.db import SessionLocal, engine
    from api.deps import pwd_ctx
    from api.main import app, ensure_columns
    from api.models import AdminUser, AuditLog, Base, RefreshToken

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await ensure_columns(connection)
    name = "routes-" + uuid4().hex[:8]
    async with SessionLocal() as db:
        user = AdminUser(username=name, password_hash=pwd_ctx.hash("right-password-123"), role="superadmin")
        db.add(user)
        await db.commit()
    answers = {}
    try:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)      # no lifespan: no router session, pollers or sync
        async with httpx.AsyncClient(transport=transport, base_url="https://console.example.org") as client:
            signed_in = await client.post("/auth/login", json={"username": name, "password": "right-password-123"})
            client.headers["Authorization"] = f"Bearer {signed_in.json()['access_token']}"
            for path, methods in app.openapi()["paths"].items():
                if "get" not in methods:
                    continue
                url = re.sub(r"\{(job_id|seq)\}", "1", path)
                url = re.sub(r"\{\w+\}", "none", url)
                try:
                    answers[path] = (await asyncio.wait_for(client.get(url), 30)).status_code
                except Exception as exc:
                    answers[path] = type(exc).__name__
    finally:
        async with SessionLocal() as db:
            for model in (RefreshToken, AuditLog):
                await db.execute(delete(model).where(model.user_id == user.id))
            await db.execute(delete(AdminUser).where(AdminUser.id == user.id))
            await db.commit()
        await engine.dispose()
    return answers


if __name__ == "__main__":
    print("ANSWERS " + json.dumps(asyncio.run(probe())), flush=True)
    os._exit(0)                            # a route may leave a client thread behind
