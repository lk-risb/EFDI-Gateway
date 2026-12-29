import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope
from .db import engine, Base
from . import models  # noqa: F401 — ensures models register with Base
from .auth import router as auth_router, _ensure_first_user
from .admin_users import router as admin_users_router
from .status import router as status_router
from .data_stats import router as data_stats_router
from .metrics import router as metrics_router
from .data_volume import router as data_volume_router, start_sampler as start_data_volume
from .access_tools import router as access_tools_router
from .config import router as config_router
from .router_apply import write_edge_roots
from .certs_bootstrap import router as certs_bootstrap_router
from .certs_inventory import router as certs_inventory_router
from .edge_control import router as edge_control_router
from .fleet import router as fleet_router, resume_jobs
from .fleet_inventory import router as fleet_inventory_router, start_inventory_poller
from .fleet_intent import router as fleet_intent_router
from .release_signers import router as release_signers_router
from .backups import router as backups_router
from .host_ops import router as host_ops_router
from .gateway_sync import guard_writes, router as gateway_sync_router, run_gateway_sync
from .fleet_pending import router as fleet_pending_router
from .fleet_registry import router as fleet_registry_router
from .deploy_credentials import router as deploy_credentials_router
from .tak_package import router as tak_package_router
from .health import router as health_router
from .branding import router as branding_router
from .publish_script import router as publish_script_router
from .oidc import router as oidc_router, OIDC_ENABLED
from .topology import router as topology_router, start_topology
from .control import router as control_router
from .audit import router as audit_router
from .logs import router as logs_router
from .shell import router as shell_router
from .config_revisions import router as config_revisions_router
from .pki import router as pki_router
from .topics import router as topics_router, start_topic_observer
from .sitaware_targets import router as sitaware_targets_router
from .sitaware_nvg_import import router as sitaware_nvg_import_router
from .tak_servers import router as tak_servers_router
from .streams import router as streams_router
from .radar_sites import router as radar_sites_router
from .release_rules import router as release_rules_router
from .device_labels import router as device_labels_router
from .vulns import router as vulns_router
from .cluster import router as cluster_router
from .app_links import router as app_links_router
from .flow import router as flow_router, run_flush as run_flow_flush
from .latency import router as latency_router
from .peers import router as peers_router
from .deps import SECRET_KEY


# create_all makes missing TABLES but never adds a column to one that exists, so a column added to a model later must be listed here too (additive,
# idempotent, PostgreSQL). Without it an upgraded gateway answers 500 on every query of that table ("column ... does not exist").
ADDED_COLUMNS = (
    ("fleet_intent", "wave_pct", "INTEGER NOT NULL DEFAULT 10"),
    ("refresh_tokens", "session_started_at", "TIMESTAMP NULL"),
    ("refresh_tokens", "replaced_at", "TIMESTAMP NULL"),
    ("refresh_tokens", "idp_refresh_token", "TEXT NULL"),
)


async def ensure_columns(conn) -> None:
    for table, column, ddl in ADDED_COLUMNS:
        await conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl}')


async def run_audit_prune() -> None:
    """audit_log grows with every action and every refused router call; keep AUDIT_RETENTION_DAYS (default 365, 0 = forever)."""
    from .auth import prune_refresh_tokens
    from .db import SessionLocal
    from .deps import prune_audit
    while True:
        try:
            async with SessionLocal() as db:
                await prune_refresh_tokens(db)
        except Exception:
            logging.getLogger(__name__).exception("refresh token prune failed")
        try:
            async with SessionLocal() as db:
                await prune_audit(db, int(os.environ.get("AUDIT_RETENTION_DAYS", "365")))
        except Exception:
            logging.getLogger(__name__).exception("audit prune failed")
        await asyncio.sleep(86400)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await ensure_columns(conn)
    await _ensure_first_user()
    try:
        write_edge_roots()
    except OSError as exc:
        logging.getLogger("uvicorn.error").error("the list of edge routers for the bridges was not written: %s", exc)
    await resume_jobs()
    inventory_task = start_inventory_poller()

    loop = asyncio.get_running_loop()
    topology_session, topology_task = start_topology(loop)
    topic_session = start_topic_observer()
    data_volume_task = start_data_volume()
    flow_flush_task = asyncio.create_task(run_flow_flush())
    audit_task = asyncio.create_task(run_audit_prune())
    gateway_sync_task = asyncio.create_task(run_gateway_sync())
    from . import fleet_mock as _fleet_mock
    demo_task = None
    if _fleet_mock.enabled():                      # the dev preview only: made-up traffic so the Live traffic panels have data
        from . import flow_demo
        demo_task = asyncio.create_task(flow_demo.run())

    yield

    flow_flush_task.cancel()
    audit_task.cancel()
    gateway_sync_task.cancel()
    if demo_task is not None:
        demo_task.cancel()
    data_volume_task.cancel()
    inventory_task.cancel()

    if topology_task is not None:
        topology_task.cancel()
        try:
            await topology_task
        except asyncio.CancelledError:
            pass
    if topology_session is not None:
        topology_session.close()
    if topic_session is not None:
        topic_session.close()


# The interactive API docs list every route (and so every attack surface) to anyone who can reach the console: off unless asked for.
_DOCS = os.environ.get("EFDI_API_DOCS", "").strip().lower() in {"1", "true", "yes", "on"}
app = FastAPI(title="Zenoh Admin API", version="1.0.0", lifespan=lifespan,
              docs_url="/docs" if _DOCS else None, redoc_url="/redoc" if _DOCS else None, openapi_url="/openapi.json" if _DOCS else None)

# Prod serves the UI from the same origin (no CORS needed at all). This origin
# is for the Vite dev server only — unset ZENOH_ADMIN_DEV_CORS_ORIGIN in prod so
# no cross-origin, credentialed requests are ever accepted.
_dev_cors_origin = os.environ.get("ZENOH_ADMIN_DEV_CORS_ORIGIN", "")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[_dev_cors_origin] if _dev_cors_origin else [],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Signed session cookie — authlib stores the OAuth state/nonce here across the
# IdP redirect round-trip. Added ONLY when OIDC is actually enabled: SessionMiddleware
# pulls in itsdangerous, an OIDC-only dependency, so importing it unconditionally
# would break boot on a deployment (e.g. a local dev venv) that skipped the
# optional OIDC deps. Reuses the JWT secret. https_only matches the secure
# refresh cookie — OIDC is prod-only (needs a real IdP + an https redirect URL).
if OIDC_ENABLED:
    from starlette.middleware.sessions import SessionMiddleware
    app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, same_site="lax", https_only=True)

app.middleware("http")(guard_writes)          # no save while a member's settings are being written here
app.include_router(auth_router)
app.include_router(admin_users_router)
app.include_router(status_router)
app.include_router(data_stats_router)
app.include_router(data_volume_router)
app.include_router(certs_inventory_router)
app.include_router(metrics_router)
app.include_router(config_router)
app.include_router(access_tools_router)
app.include_router(certs_bootstrap_router)
app.include_router(edge_control_router)
app.include_router(fleet_router)
app.include_router(fleet_inventory_router)
app.include_router(fleet_intent_router)
app.include_router(release_signers_router)
app.include_router(backups_router)
app.include_router(host_ops_router)
app.include_router(gateway_sync_router)
app.include_router(fleet_pending_router)
app.include_router(fleet_registry_router)
app.include_router(deploy_credentials_router)
app.include_router(radar_sites_router)
app.include_router(release_rules_router)
app.include_router(device_labels_router)
app.include_router(vulns_router)
app.include_router(cluster_router)
app.include_router(app_links_router)
app.include_router(flow_router)
app.include_router(latency_router)
app.include_router(peers_router)
app.include_router(tak_package_router)
app.include_router(health_router)
app.include_router(branding_router)
app.include_router(publish_script_router)
app.include_router(oidc_router)
app.include_router(topology_router)
app.include_router(control_router)
app.include_router(audit_router)
app.include_router(logs_router)
app.include_router(shell_router)
app.include_router(config_revisions_router)
app.include_router(pki_router)
app.include_router(topics_router)
app.include_router(sitaware_targets_router)
app.include_router(sitaware_nvg_import_router)
app.include_router(tak_servers_router)
app.include_router(streams_router)


class SPAStaticFiles(StaticFiles):
    """Fall back to index.html for unknown client-side routes so the router
    can take over on direct navigation, refresh, or browser back/forward —
    otherwise a missing static file 404s as raw JSON instead of loading the app."""

    async def get_response(self, path: str, scope: Scope):
        is_index = path in ("", "index.html")
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            # StaticFiles.get_response raises starlette.exceptions.HTTPException
            # directly — fastapi.HTTPException is a SUBCLASS of it, so catching
            # fastapi's version here never matches and every client-side route
            # (e.g. /config) 404s as raw JSON instead of falling back to the SPA.
            if exc.status_code == 404 and "." not in path.rsplit("/", 1)[-1]:
                is_index = True
                response = await super().get_response("index.html", scope)
            else:
                raise
        # index.html has to be revalidated on every load — it's the only thing
        # naming which hashed asset/index-*.js is current. Without this,
        # nothing here ever told the browser it COULDN'T just reuse its own
        # heuristic cache of index.html indefinitely, so a redeploy could
        # silently keep serving a stale page referencing old, still-present
        # (but now-superseded) hashed assets — confirmed live: a shipped fix
        # sat unreachable in exactly this way until a manual hard-refresh.
        # Every other file here is content-hashed by Vite (a real code change
        # always gets a new filename), so those are safe to cache forever.
        response.headers["Cache-Control"] = (
            "no-store" if is_index else "public, max-age=31536000, immutable"
        )
        return response


STATIC_DIR = "/app/static"
if os.path.isdir(STATIC_DIR):
    app.mount("/", SPAStaticFiles(directory=STATIC_DIR, html=True), name="static")
