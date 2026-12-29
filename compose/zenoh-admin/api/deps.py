import os
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from jwt import InvalidTokenError
from passlib.context import CryptContext
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from .db import get_db
from .models import AdminUser, AuditLog

SECRET_KEY = os.environ.get("ZENOH_ADMIN_SECRET_KEY", "")
if not SECRET_KEY:
    raise RuntimeError("ZENOH_ADMIN_SECRET_KEY environment variable is required and must not be empty")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 15

pwd_ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer = HTTPBearer(auto_error=False)


def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode["exp"] = expire
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> AdminUser:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid token")
    except InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

    result = await db.execute(select(AdminUser).where(AdminUser.id == user_id, AdminUser.is_active.is_(True)))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="User not found or inactive")
    return user


def require_role(*roles: str):
    async def _check(user: AdminUser = Depends(get_current_user)) -> AdminUser:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user
    return _check


async def write_audit(db: AsyncSession, user_id: str | None, action: str, detail: str | None = None):
    db.add(AuditLog(user_id=user_id, action=action, detail=detail))
    await db.commit()


# Routes that answer without a login (router-signed calls, enrolment) are open to anyone who can reach the console: a flood of bad requests
# must not cost a signature check, a database write and an audit row each. Per client address, sliding minute; the table itself is bounded.
_HITS: dict[tuple[str, str], deque] = {}
_HITS_MAX = 10_000


def _source(host: str) -> str:
    """One IPv6 /64 is one customer: key it by the prefix, or a single host walks through 2^64 addresses to dodge the limit."""
    if ":" in host:
        try:
            import ipaddress
            return str(ipaddress.ip_network(f"{host}/64", strict=False))
        except ValueError:
            pass
    return host


def rate_limit(request: Request, bucket: str, per_minute: int = 30) -> None:
    now = time.monotonic()
    key = (bucket, _source(getattr(getattr(request, "client", None), "host", None) or "?"))
    hits = _HITS.get(key)
    if hits is None:
        if len(_HITS) >= _HITS_MAX:                       # drop the idle ones first; if still full, forget the oldest
            for k in [k for k, v in _HITS.items() if not v or now - v[-1] > 60]:
                del _HITS[k]
            if len(_HITS) >= _HITS_MAX:
                del _HITS[next(iter(_HITS))]
        hits = _HITS[key] = deque()
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= per_minute:
        raise HTTPException(status_code=429, detail="too many requests", headers={"Retry-After": "60"})
    hits.append(now)


async def prune_audit(db: AsyncSession, days: int) -> int:
    """Delete audit rows older than `days` (0 keeps everything). Returns how many went."""
    if days <= 0:
        return 0
    from sqlalchemy import delete
    result = await db.execute(delete(AuditLog).where(AuditLog.timestamp < datetime.now(timezone.utc) - timedelta(days=days)))
    await db.commit()
    return result.rowcount or 0


# Open WebSocket sessions (log tail, shell) per user: each holds a thread or a socket for up to 30 minutes, and a stolen login
# could otherwise open them without end. acquire/release are plain counters (one event loop, no lock needed).
_STREAMS: dict[str, int] = {}


def acquire_stream(key: str, cap: int) -> bool:
    if _STREAMS.get(key, 0) >= cap:
        return False
    _STREAMS[key] = _STREAMS.get(key, 0) + 1
    return True


def release_stream(key: str) -> None:
    n = _STREAMS.get(key, 0) - 1
    if n > 0:
        _STREAMS[key] = n
    else:
        _STREAMS.pop(key, None)
