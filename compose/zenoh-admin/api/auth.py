import asyncio
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Cookie
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import case, delete, func, literal, or_, select, update

from .db import get_db, SessionLocal
from .models import AdminUser, RefreshToken, UTCDateTime
from .schemas import LoginRequest, ShellElevateRequest, ShellTicketResponse, TokenResponse, WsTicketResponse
from .deps import get_current_user, pwd_ctx, create_access_token, rate_limit, write_audit

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_TOKEN_EXPIRE_DAYS = 7
SESSION_MAX_DAYS = 30                 # from the sign-in, however often the session is renewed
SSO_UNCHECKED_MAX_HOURS = 12          # single sign-on without a provider refresh token: the provider cannot be asked at a renewal
REUSE_GRACE_SECONDS = 10              # two tabs that renew at once
LOCKOUT_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
LOCK_HINT = f"After {LOCKOUT_ATTEMPTS} wrong passwords, wait {LOCKOUT_MINUTES} minutes."
SHELL_TICKET_EXPIRE_MINUTES = 5
WS_TICKET_EXPIRE_SECONDS = 30

_shell_tickets: dict[str, tuple[str, datetime]] = {}
_ws_tickets: dict[str, tuple[str, str, datetime]] = {}

# Fixed bcrypt hash with no matching password, verified against on an unknown
# username so pwd_ctx.verify() always runs one bcrypt round regardless of
# whether the username exists — otherwise a known-user login incurs ~100ms of
# bcrypt work while an unknown-user login returns immediately, letting an
# attacker enumerate valid usernames by timing /auth/login responses.
_DUMMY_HASH = "$2b$12$C6UzMDM.H6dfI/f/IKcEeO7oCe1cJXTh8g3wJHKfB8YkKuNAZbEUC"


def _token_claims(user: AdminUser) -> dict[str, str]:
    return {
        "sub": user.id,
        "role": user.role,
        "username": user.username,
        "auth_provider": user.auth_provider,
    }


def _purge_expired_tickets() -> None:
    now = datetime.now(timezone.utc)
    for store in (_shell_tickets, _ws_tickets):
        for key, entry in list(store.items()):
            if entry[-1] <= now:
                store.pop(key, None)


def _session_end(user: AdminUser, started: datetime, provider_token: str | None) -> datetime:
    if user.auth_provider == "oidc" and not provider_token:
        return started + timedelta(hours=SSO_UNCHECKED_MAX_HOURS)
    return started + timedelta(days=SESSION_MAX_DAYS)


def create_refresh_token(user: AdminUser, started: datetime | None = None, provider_token: str | None = None) -> tuple[RefreshToken, str]:
    """Create a stored refresh-token row and return it with its raw cookie value. `started` is the sign-in the session descends from."""
    raw_refresh = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_refresh.encode()).hexdigest()
    now = datetime.now(timezone.utc)
    started = started or now
    expires = min(now + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS), _session_end(user, started, provider_token))
    row = RefreshToken(user_id=user.id, token_hash=token_hash, expires_at=expires, session_started_at=started, idp_refresh_token=provider_token)
    return row, raw_refresh


def set_refresh_cookie(response: Response, raw_refresh: str, row: RefreshToken) -> None:
    response.set_cookie(
        "refresh_token",
        raw_refresh,
        httponly=True,
        samesite="lax",
        secure=True,
        path="/",
        max_age=int((row.expires_at - datetime.now(timezone.utc)).total_seconds()),
    )


async def prune_refresh_tokens(db: AsyncSession) -> None:
    await db.execute(delete(RefreshToken).where(RefreshToken.expires_at <= datetime.now(timezone.utc)))
    await db.commit()


async def check_password(db: AsyncSession, user: AdminUser | None, password: str) -> bool:
    """The one place a password is checked. The attempt is counted, in the database, before the password is looked at: parallel requests
    cannot get more than LOCKOUT_ATTEMPTS guesses. A locked account and an unknown one cost the same bcrypt round and answer False."""
    charged = False
    if user:
        now = datetime.now(timezone.utc)
        attempts = func.coalesce(AdminUser.failed_logins, 0) + 1
        last = attempts >= LOCKOUT_ATTEMPTS
        result = await db.execute(
            update(AdminUser)
            .where(AdminUser.id == user.id, or_(AdminUser.locked_until.is_(None), AdminUser.locked_until <= now))
            .values(failed_logins=case((last, 0), else_=attempts),
                    locked_until=case((last, literal(now + timedelta(minutes=LOCKOUT_MINUTES), UTCDateTime())), else_=None))
            .execution_options(synchronize_session=False))
        charged = result.rowcount == 1
        await db.commit()
    # In a thread: bcrypt takes a quarter of a second, and this one process also serves the edges and the sync.
    password_ok = await asyncio.to_thread(pwd_ctx.verify, password, user.password_hash if charged else _DUMMY_HASH)
    if not (charged and password_ok):
        return False
    await db.execute(update(AdminUser).where(AdminUser.id == user.id).values(failed_logins=0, locked_until=None)
                     .execution_options(synchronize_session=False))
    await db.commit()
    return True


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    rate_limit(request, "login", 20)
    result = await db.execute(select(AdminUser).where(AdminUser.username == body.username, AdminUser.is_active.is_(True)))
    user = result.scalar_one_or_none()

    if not await check_password(db, user, body.password):
        raise HTTPException(status_code=401, detail=f"Invalid credentials. {LOCK_HINT}")

    access_token = create_access_token(_token_claims(user))

    refresh_row, raw_refresh = create_refresh_token(user)
    db.add(refresh_row)
    await db.commit()

    set_refresh_cookie(response, raw_refresh, refresh_row)
    await write_audit(db, user.id, "login")
    return TokenResponse(access_token=access_token)


@router.get("/verify", status_code=204)
async def verify(_user: AdminUser = Depends(get_current_user)) -> Response:
    """204 when the request carries a valid access token of an active user, 401 otherwise. The Caddy proxy asks this (forward_auth) before it lets a
    request through to something that has no login of its own (the video wall's WHEP signalling)."""
    return Response(status_code=204)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(response: Response, refresh_token: str = Cookie(None), db: AsyncSession = Depends(get_db)):
    if not refresh_token:
        raise HTTPException(status_code=401, detail="No refresh token")
    token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()
    result = await db.execute(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )
    token = result.scalar_one_or_none()
    now = datetime.now(timezone.utc)                  # after the row lock: a second tab has waited for the first one here
    if not token or token.revoked or token.expires_at <= now:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    user_result = await db.execute(select(AdminUser).where(AdminUser.id == token.user_id, AdminUser.is_active.is_(True)))
    user = user_result.scalar_one_or_none()
    if not user:
        token.revoked = True
        await db.commit()
        raise HTTPException(status_code=401, detail="User inactive")

    # A row from before the upgrade has no start: take the moment it was issued.
    started = token.session_started_at or token.expires_at - timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    if now >= _session_end(user, started, token.idp_refresh_token):
        raise HTTPException(status_code=401, detail="Session expired. Sign in again.")

    # Refresh cookies are single-use. A second tab of the same browser can send the old one just after the first tab renewed it: for a few
    # seconds it gets an access token, and no cookie (the browser already holds the new one). Never for a revoked row.
    if token.replaced_at:
        return TokenResponse(access_token=create_access_token(_token_claims(user)))

    provider_token = token.idp_refresh_token
    if user.auth_provider == "oidc":
        from . import oidc                            # oidc imports this module
        still_allowed = oidc.OIDC_ENABLED
        if still_allowed and provider_token:
            provider_token = await oidc.renew_at_provider(provider_token)
            still_allowed = provider_token is not None
        if not still_allowed:
            token.revoked = True
            await db.commit()
            await write_audit(db, user.id, "session_ended_by_sso")
            raise HTTPException(status_code=401, detail="Single sign-on ended this session")

    token.session_started_at = started
    token.replaced_at = datetime.now(timezone.utc)
    # The used row runs out too, not only by `replaced_at`: after a rollback, older code would accept it for its full week.
    token.expires_at = min(token.expires_at, token.replaced_at + timedelta(seconds=REUSE_GRACE_SECONDS))
    refresh_row, raw_refresh = create_refresh_token(user, started, provider_token)
    db.add(refresh_row)
    await db.commit()
    set_refresh_cookie(response, raw_refresh, refresh_row)

    access_token = create_access_token(_token_claims(user))
    return TokenResponse(access_token=access_token)


@router.post("/logout")
async def logout(response: Response, refresh_token: str = Cookie(None), db: AsyncSession = Depends(get_db)):
    if refresh_token:
        token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()
        result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
        token = result.scalar_one_or_none()
        if token:
            token.revoked = True
            if token.session_started_at:              # the rows this one replaced must not renew in their last seconds
                await db.execute(update(RefreshToken).where(RefreshToken.user_id == token.user_id,
                                                            RefreshToken.session_started_at == token.session_started_at).values(revoked=True))
            await db.commit()
    response.delete_cookie("refresh_token")
    return {"status": "logged out"}


@router.post("/ws-ticket", response_model=WsTicketResponse)
async def ws_ticket(user: AdminUser = Depends(get_current_user)):
    if user.role not in {"admin", "superadmin"}:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    _purge_expired_tickets()
    raw = secrets.token_urlsafe(32)
    ticket_hash = hashlib.sha256(raw.encode()).hexdigest()
    expires = datetime.now(timezone.utc) + timedelta(seconds=WS_TICKET_EXPIRE_SECONDS)
    _ws_tickets[ticket_hash] = (user.id, user.role, expires)
    return WsTicketResponse(ticket=raw, expires_at=expires)


def consume_ws_ticket(ticket: str) -> tuple[str, str] | None:
    ticket_hash = hashlib.sha256(ticket.encode()).hexdigest()
    entry = _ws_tickets.pop(ticket_hash, None)
    if not entry or entry[2] <= datetime.now(timezone.utc):
        return None
    return entry[0], entry[1]


@router.post("/shell-elevate", response_model=ShellTicketResponse)
async def shell_elevate(
    body: ShellElevateRequest,
    db: AsyncSession = Depends(get_db),
    user: AdminUser = Depends(get_current_user),
):
    if user.role != "superadmin":
        raise HTTPException(status_code=403, detail="Superadmin only")
    if user.auth_provider != "local":
        raise HTTPException(status_code=403, detail="Shell requires a local break-glass account")
    # 400, not 401: the console answers a 401 by renewing and sending the request again, which would count one typing error twice.
    if not await check_password(db, user, body.password):
        raise HTTPException(status_code=400, detail=f"Invalid password. {LOCK_HINT}")
    _purge_expired_tickets()
    raw = secrets.token_urlsafe(32)
    ticket_hash = hashlib.sha256(raw.encode()).hexdigest()
    expires = datetime.now(timezone.utc) + timedelta(minutes=SHELL_TICKET_EXPIRE_MINUTES)
    _shell_tickets[ticket_hash] = (user.id, expires)
    await write_audit(db, user.id, "shell_elevate")
    return ShellTicketResponse(ticket=raw, expires_at=expires)


def consume_shell_ticket(ticket: str) -> str | None:
    ticket_hash = hashlib.sha256(ticket.encode()).hexdigest()
    entry = _shell_tickets.pop(ticket_hash, None)
    if not entry or entry[1] <= datetime.now(timezone.utc):
        return None
    return entry[0]


async def _ensure_first_user():
    first_user = os.environ.get("ZENOH_ADMIN_FIRST_USER", "admin")
    first_pass = os.environ.get("ZENOH_ADMIN_FIRST_PASS", "")
    if not first_pass:
        return

    async with SessionLocal() as db:
        # Only on an empty table: a deleted or renamed first account must not come back with the install password at the next restart.
        if (await db.execute(select(AdminUser.id).limit(1))).scalar_one_or_none() is None:
            user = AdminUser(
                username=first_user,
                password_hash=pwd_ctx.hash(first_pass),
                role="superadmin",
                created_by="install",
            )
            db.add(user)
            await db.commit()
            print(f"[zenoh-admin] First superadmin created: {first_user}", flush=True)
