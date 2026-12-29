"""The Forgejo read credential that routers use when the gateway tells them to update.

An update on a router pulls the release from the private Forgejo repository. The credential (a READ-ONLY token of a machine user such as
efdi-deploy) is entered once, here, in the WebUI, and kept only on the gateway in a mode-0600 file. A router does not store it: when `update.sh`
runs without a terminal, git asks the router's credential helper (compose/control/fetch_deploy_credentials.py), which sends a request signed with
the router's own certificate to POST /api/deploy-credentials/fetch. The gateway checks that the certificate chains to the EFDI CA, that its name ends
in -edge or -inter, that the request is fresh and not a replay, and answers over TLS. A router that has been thrown out is not served: the name must also be on the gateway's own list of who is on the network (the Router settings page's
Edge routers, and the Trusted peers that are -inter), read live from the router config; if that cannot be read, nobody is served. The token is
never shown again, never put in a command,
the audit log or an error message; only the user name and host are audited.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.x509.oid import NameOID
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .deps import rate_limit, require_role, write_audit
from .router_access import behind
from .signed_command import CommandError, verify

router = APIRouter(prefix="/api/deploy-credentials", tags=["deploy-credentials"])
_superadmin = require_role("superadmin")

_PATH = Path(os.environ.get("EFDI_DEPLOY_CRED_PATH", "/zenoh-config/deploy-credentials.json"))
_LOCK = threading.RLock()
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(:[0-9]{1,5})?$")
_USER_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_TOKEN_RE = re.compile(r"^[\x21-\x7e]{8,256}$")                  # printable, no spaces
_ROUTER_SUFFIXES = ("-edge", "-inter")
_FRESH_S = 60
_LAST_COUNTER: dict[str, int] = {}                               # per router name; a request is accepted once


def _read() -> dict | None:
    try:
        value = json.loads(_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) and all(isinstance(value.get(k), str) and value[k] for k in ("host", "username", "token")) else None


def _write(value: dict) -> None:
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".deploy-credentials.", dir=str(_PATH.parent), text=True)
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, _PATH)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


class CredentialsIn(BaseModel):
    host: str
    username: str
    token: str


def allowed_router_names() -> set[str]:
    """Certificate names (lower case) of the routers this gateway lets in: the Edge routers of the Router settings page and the -inter Trusted peers.
    Taking a router off that list (and removing its certificate) is what stops it getting the credential. Unreadable config: nobody."""
    from . import router_config
    try:
        fields = router_config.read_fields()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return set()
    # a router behind a T2 has its certificate from that T2: listing it must not admit a namesake of ours
    names = {root.rsplit("/", 1)[-1].lower() for root in fields.edge_routers if not behind(root)}
    return names | {n.lower() for n in fields.trusted_peers if n.lower().endswith(_ROUTER_SUFFIXES)}


def _ca_root() -> bytes:
    path = os.path.join(os.environ.get("EFDI_CERT_DIR", "/certs/efdi"), "efdi-ca-root.pem")
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise HTTPException(status_code=503, detail="this gateway has no EFDI CA root to check routers against") from exc


def authorize_router(envelope: dict, root_pem: bytes, now: float | None = None, action: str = "fetch", target: str = "deploy-credentials") -> str:
    """The router's name when `envelope` is a fresh, signed, not repeated request from a certificate of a router (-edge, -inter); else CommandError."""
    chain = envelope.get("chain") if isinstance(envelope, dict) else None
    try:
        leaf = x509.load_pem_x509_certificates(chain.encode())[0]
    except (AttributeError, ValueError, IndexError) as exc:
        raise CommandError("no readable certificate") from exc
    names = {a.value for a in leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)}
    router_names = {n for n in names if n.lower().endswith(_ROUTER_SUFFIXES)}
    if not router_names:
        raise CommandError("this certificate does not belong to a router")
    name = sorted(router_names)[0]
    with _LOCK:
        key = f"{name}:{action}"
        payload = verify(envelope, root_pem=root_pem, signers={name}, target=target, last_counter=_LAST_COUNTER.get(key, 0), now=now)
        if payload["action"] != action:
            raise CommandError(f"not a {action} request")
        if abs((time.time() if now is None else now) - payload["issued_at"]) > _FRESH_S:
            raise CommandError("request is stale (check both clocks)")
        _LAST_COUNTER[key] = payload["counter"]
    return name


@router.get("")
async def status(_=Depends(_superadmin)):
    stored = _read()
    return {"configured": stored is not None, "host": stored["host"] if stored else None, "username": stored["username"] if stored else None,
            "updated_at": datetime.fromtimestamp(_PATH.stat().st_mtime, timezone.utc).isoformat() if stored else None}


@router.put("")
async def set_credentials(body: CredentialsIn, actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    host, username, token = body.host.strip().lower(), body.username.strip(), body.token.strip()
    if not _HOST_RE.fullmatch(host):
        raise HTTPException(status_code=400, detail="host must be a host name, for example git.example.org (no https://, no path)")
    if not _USER_RE.fullmatch(username):
        raise HTTPException(status_code=400, detail="user name: letters, digits and . _ @ - only (at most 64)")
    if not _TOKEN_RE.fullmatch(token):
        raise HTTPException(status_code=400, detail="the token must be 8 to 256 printable characters without spaces")
    with _LOCK:
        _write({"host": host, "username": username, "token": token})
    await write_audit(db, actor.id, "deploy_credentials_set", f"host={host} username={username}")
    return {"configured": True, "host": host, "username": username}


@router.delete("")
async def clear_credentials(actor=Depends(_superadmin), db: AsyncSession = Depends(get_db)):
    with _LOCK:
        try:
            _PATH.unlink()
        except FileNotFoundError:
            pass
    await write_audit(db, actor.id, "deploy_credentials_cleared", None)
    return {"configured": False}


@router.post("/fetch")
async def fetch(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Called by a router (not by a person): authenticated by the signature, not by a WebUI login."""
    rate_limit(request, "deploy")
    response.headers["Cache-Control"] = "no-store"
    raw = await request.body()
    if len(raw) > 32 * 1024:
        raise HTTPException(status_code=413, detail="too large")
    try:
        envelope = json.loads(raw)
        name = authorize_router(envelope, _ca_root())
    except (ValueError, CommandError) as exc:
        raise HTTPException(status_code=403, detail=str(exc) if isinstance(exc, CommandError) else "not a signed request") from exc
    from .fleet_registry import is_revoked
    if await is_revoked(db, name):
        await write_audit(db, None, "deploy_credentials_refused", f"router={name} reason=revoked")
        raise HTTPException(status_code=403, detail="this router has been revoked")
    if name.lower() not in allowed_router_names():
        from .fleet_pending import note_waiting
        await note_waiting(db, name, getattr(getattr(request, "client", None), "host", "") or "", "deploy-credentials")       # offered for approval on the Edge routers page
        await write_audit(db, None, "deploy_credentials_refused", f"router={name} reason=not on this gateway's list of routers")
        raise HTTPException(status_code=403, detail="this router is not on this gateway's list of routers")
    stored = _read()
    if stored is None:
        raise HTTPException(status_code=404, detail="no deploy credentials are set on this gateway")
    await write_audit(db, None, "deploy_credentials_served", f"router={name} host={stored['host']}")
    return {"host": stored["host"], "username": stored["username"], "password": stored["token"]}
