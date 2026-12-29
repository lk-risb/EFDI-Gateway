"""Several gateways managed as one: equals with a version number, no main gateway and no election.

Each gateway keeps the console. The settings that must be the same everywhere form one shared document:
  members        the gateways themselves (certificate name and console URL)
  config         Edge routers, Partners (read-only) and Shared keys of the router config
  intent         the fleet intent: settings, release, canaries, waves (its own version number travels with it)
  release_rules  the onward release rules
  signers        who may sign a release tag
  endpoints      the TAK server rows (plain settings; a row's certificate files stay on each gateway)
  users          the local console accounts: name, role and password hash, so one login works on every gateway (one console address in front
                 of all of them fails over like the NetBird front); never sessions, lockout counters or single sign-on accounts (those follow
                 the identity provider)
What stays local, never synced: the gateway's certificate, name and address, its Trusted peers, Gateway peers and Upstream limits (each site
has its own upstream), every secret (TAK client keys, the SitaWare NVG export URL and passwords, link credentials), the SitaWare rows and
history.

Accounts are matched by name. A shared account is added or updated here; a local account the shared list no longer has is deactivated, never
deleted (audit rows point at it). A password change or a deactivation ends that account's sessions here. A list without a superadmin (it
would lock every console out) or with a bad entry is not taken: the accounts stay as they are, the member row says why, and the other
sections still count. A document from a gateway on older code has no `users` section and leaves the accounts alone; a joining gateway
waits for a member whose document carries them. The accounts are applied first, and a failure there stops that adoption (retried).

The same signed member-only request also carries the gateway fleet view (`status`) and fleet actions (`act`: update to the declared release,
roll back, restart the native services, run the health check), so any gateway's console manages all of them: there is no main gateway, and a
member that is down simply shows as unreachable on the others.

The document has a version and the name of the gateway that made it. An edit on any gateway is noticed by a changed digest and gets
version + 1. Every minute or so each gateway asks every other member for its (version, origin) with a request signed by its own certificate,
answered only to a listed member and signed in return. The higher (version, origin) wins and is applied; a gateway that was away adopts it when
it comes back. Two gateways edited before they talked: the one that takes the higher document keeps its own changes in it (`merge`, against the
newest document both descend from, known from the short hashes each remembers) and the result is a newer version for the others. Only a setting
changed on both sides is lost on one: the higher side's value stands, except that a removal always wins. The replaced document is then kept in
`overridden` (last five, and an audit entry). Without a common document (older code, or more than HISTORY versions apart) the higher document
is taken whole. Island-mode rule: a failed or partial read changes nothing.

Joining a gateway takes two entries: add it to the members on any existing gateway, and give the new one at least one existing member with
`join` set. A joining gateway does not count its own edits, tells the others it has nothing to give (version 0, no document) and takes the
first member document that names it, whatever its version; then it counts edits as usual. Without that, a fresh gateway whose name sorts
higher would win a version tie and replace the group's accounts and settings with its installer defaults.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
import shutil
import socket
import ssl
import stat
import tempfile
import time
import urllib.error
import urllib.request
import weakref
from pathlib import Path

from cryptography import x509
from cryptography.x509.oid import NameOID
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .db import SessionLocal, get_db
from .deps import rate_limit, require_role, write_audit
from .save_guard import unchanged_since_load, version_of
from .signed_command import CommandError, sign, verify

router = APIRouter(prefix="/api/gateway-sync", tags=["gateway-sync"])
STATE_PATH = Path(os.environ.get("EFDI_GATEWAY_SYNC_PATH", "/zenoh-config/gateway-sync.json"))
INTERVAL_S = 60
RETRY_S, RETRY_MAX_S = 600, 86400                   # an apply that failed can restart the router: 10 minutes, then twice as long each time, up to a day
TIMEOUT_S = 15
MAX_MEMBERS = 16
MAX_DOC_BYTES = 512 * 1024
HISTORY = 16                                        # documents remembered for the merge: a gateway further behind than this has no common one
_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_URL = re.compile(r"^https://[A-Za-z0-9.\-\[\]:]{1,253}(:[0-9]{1,5})?$")
_LAST_COUNTER: dict[str, int] = {}
_CONSOLE_CA: dict[str, str] = {}                  # member name -> the CA of its console (ask)
_CADDY_CA_URL = "http://127.0.0.1:2019/pki/ca/local"     # Caddy's own admin address, only on this host
SECTIONS = ("members", "config", "intent", "release_rules", "signers", "endpoints", "users")
CONFIG_KEYS = ("edge_routers", "partners", "share_keys")
OPTIONAL_SECTIONS = ("users",)                     # absent in a document from a gateway on older code: that part is left alone
_BCRYPT = re.compile(r"\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}")       # the only scheme of deps.pwd_ctx
_LOCAL_ONLY_ROW_KEYS = ("cert", "key", "ca")       # file paths of a TAK row's own certificate: per gateway
OPS = ("now", "rollback", "os", "restart", "health")    # fleet actions one gateway may order on another
ACTIONS = ("sync", "status", "act", "console-ca")
_APPLYING: list = []                              # not empty while a member's document is being applied here (the router restarts: minutes)
_WRITES = {"active": 0, "count": 0}              # saves of shared settings here: in flight now, and how often one has started or ended
# Every route that writes a part of the shared document.
_WRITE_PATHS = ("/api/config", "/api/release-rules", "/api/fleet/signers", "/api/fleet/intent", "/api/fleet/pending", "/api/tak-servers",
                "/api/admin-users", "/api/certs/bootstrap", "/api/certs/step-ca", "/api/gateway-sync/members",
                "/api/fleet/registry")      # revoking a router takes it off the config's list
_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()      # one per event loop: an asyncio.Lock belongs to the loop that first waits on it
_READ_ONLY = ("/api/config/render", "/api/config/validate", "/api/config/why")


async def guard_writes(request: Request, call_next):
    """A save and the adoption of a member's document never run over each other: one would write its older copy over the other.
    Saves run one after another: each reads, changes and writes."""
    path = request.url.path.rstrip("/")
    if request.method not in ("PUT", "POST", "PATCH", "DELETE") or path in _READ_ONLY or not any(
            path == p or path.startswith(p + "/") for p in _WRITE_PATHS):
        return await call_next(request)
    await request.body()      # all of it before the wait below: a client that never ends its request must not hold up everyone's saves
    if _APPLYING:
        return JSONResponse({"detail": "settings from another gateway or from git are being applied: reload the page and save again"}, status_code=409)
    _WRITES["active"] += 1
    _WRITES["count"] += 1
    try:
        async with _LOCKS.setdefault(asyncio.get_running_loop(), asyncio.Lock()):
            return await call_next(request)
    finally:
        _WRITES["active"] -= 1
        _WRITES["count"] += 1
_BUSY: set[str] = set()                           # one fleet action at a time per target gateway
_SENT = [0]


def _counter() -> int:
    """Strictly increasing per process, so two requests or answers in the same millisecond are never taken for a replay."""
    _SENT[0] = max(_SENT[0] + 1, int(time.time() * 1000))
    return _SENT[0]


# ---- pure parts -----------------------------------------------------------------------------------------------------------------------

def digest(doc: dict) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def clean_members(members: list) -> list[dict]:
    """Validated, de-duplicated by name (case-insensitive), sorted. ValueError names the bad entry."""
    out: dict[str, dict] = {}
    if not isinstance(members, list) or len(members) > MAX_MEMBERS:
        raise ValueError(f"at most {MAX_MEMBERS} gateways")
    for member in members:
        name, url = (member or {}).get("name"), str((member or {}).get("url") or "").rstrip("/")
        if not isinstance(name, str) or not _NAME.fullmatch(name) or not _URL.fullmatch(url):
            raise ValueError(f"a member needs a certificate name and an https console URL: {member!r}"[:200])
        out[name.lower()] = {"name": name, "url": url}
    return [out[k] for k in sorted(out)]


def newer(theirs: tuple[int, str], mine: tuple[int, str]) -> bool:
    """Higher version wins; the same version made by two gateways is settled by the origin name, the same way everywhere."""
    return (int(theirs[0]), str(theirs[1])) > (int(mine[0]), str(mine[1]))


# ---- merging two changes made before the gateways talked ---------------------------------------------------------------------------------

def _items_key(section: str, row: dict) -> str:
    return row["username"] if section == "users" else f"{row.get('source')}|{row.get('affiliation', '')}"


def _items(doc: dict) -> dict[tuple[str, str], object]:
    """The document as separate settings, so that changes of different ones never replace each other."""
    out: dict[tuple[str, str], object] = {}
    out.update((("members", m["name"].lower()), m) for m in doc["members"])
    out.update(((f"config.{k}", v), v) for k in CONFIG_KEYS for v in doc["config"].get(k, []))
    out.update((("release_rules", _items_key("release_rules", r)), r) for r in doc["release_rules"])
    out.update((("signers", line), line) for line in doc["signers"].splitlines())
    out.update((("endpoints", str(r.get("name"))), r) for r in doc["endpoints"]["tak"])
    out.update((("users", _items_key("users", u)), u) for u in doc.get("users") or [])
    out.update((("intent.settings", k), v) for k, v in doc["intent"]["settings"].items())
    out.update((("intent", k), v) for k, v in doc["intent"].items() if k not in ("settings", "version"))
    return out


def _print(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:12]


def prints(doc: dict) -> dict[str, str]:
    """What is remembered of a document: one short hash per setting, so no password hash is written to the state file."""
    return {_print(list(key)): _print(value) for key, value in _items(doc).items()}


def remember(state: dict, version: int, origin: str, doc: dict) -> None:
    add_history(state, [[version, origin, prints(doc)]])


def add_history(state: dict, entries: list) -> None:
    """Keep the newest HISTORY documents this gateway's settings descend from, its own and those a member's document descends from."""
    kept = {(int(v), str(o)): p for v, o, p in [*(state.get("history") or []), *entries]}
    state["history"] = [[v, o, kept[v, o]] for v, o in sorted(kept)[-HISTORY:]]


def common_base(mine: list, theirs) -> dict | None:
    """The newest document both sides descend from; None when there is none (or the member runs older code)."""
    try:
        known = {(int(v), str(o)) for v, o, _ in theirs}
    except (TypeError, ValueError):
        return None
    shared = [(int(v), str(o), p) for v, o, p in mine or [] if (int(v), str(o)) in known]
    return max(shared, key=lambda entry: entry[:2])[2] if shared else None


def merge(base: dict, mine: dict, theirs: dict) -> tuple[dict, list[str]]:
    """`theirs` (the newer one) with what only this gateway changed since `base`; also the sections where its change could not be kept.
    A setting changed on both sides is theirs, except that a removal always wins: nothing cut or deactivated comes back by itself."""
    a, b, lost = _items(mine), _items(theirs), set()
    out: dict[tuple[str, str], object] = {}
    gone = object()                                   # not the same as a setting whose value is None (no release declared)
    for key in [*b, *(k for k in a if k not in b)]:
        m, t, old = a.get(key, gone), b.get(key, gone), base.get(_print(list(key)))
        print_m, print_t = None if m is gone else _print(m), None if t is gone else _print(t)
        value = t
        if print_m != print_t:
            if print_t == old:
                value = m
            elif print_m != old:                      # both changed it
                value = gone if m is gone or t is gone else t
                if print_m != (None if value is gone else _print(value)):
                    lost.add(key[0].split(".")[0])
        if value is not gone:
            out[key] = value

    def section(name: str) -> list:
        return [value for (s, _), value in out.items() if s == name]
    intent = {**{k: v for (s, k), v in out.items() if s == "intent"}, "settings": {k: v for (s, k), v in out.items() if s == "intent.settings"}}
    intent["version"] = theirs["intent"]["version"]
    if intent != theirs["intent"]:                    # the Edge routers take an intent by its number
        intent["version"] = max(mine["intent"]["version"], theirs["intent"]["version"]) + 1
    merged = {**theirs,
              "members": clean_members(section("members")),
              "config": {k: sorted(section(f"config.{k}")) for k in CONFIG_KEYS},
              "intent": intent,
              "release_rules": section("release_rules"),
              "signers": "".join(line + "\n" for line in section("signers")),
              "endpoints": {"tak": shared_rows(section("endpoints"))}}
    if "users" in theirs:
        users = sorted(section("users"), key=lambda u: u["username"])
        merged["users"] = users if any(u["role"] == "superadmin" for u in users) else theirs["users"]
    return merged, sorted(lost)


def note_local_change(state: dict, doc: dict, me: str) -> bool:
    """An edit made on this gateway shows as a changed digest: it becomes version + 1 with this gateway as origin. True when it did."""
    current = digest(doc)
    if state.get("digest") == current:
        return False
    state.update(version=int(state.get("version", 0)) + 1, origin=me, digest=current)
    remember(state, state["version"], me, doc)
    return True


def differing(a: dict, b: dict) -> list[str]:
    """The sections `b` would change in `a` (a section `b` does not carry changes nothing)."""
    return [s for s in SECTIONS if s in b and a.get(s) != b.get(s)]


def clean_users(users) -> list[dict]:
    """The shared accounts: local accounts only, each {username, password_hash (bcrypt), role}, sorted by name, at least one superadmin.
    ValueError otherwise, so a bad list is never applied."""
    from .admin_users import VALID_ROLES, _USERNAME_RE
    if not isinstance(users, list):
        raise ValueError("bad users section")
    out: dict[str, dict] = {}
    for user in users:
        if not isinstance(user, dict) or set(user) != {"username", "password_hash", "role"}:
            raise ValueError("bad account entry")
        name, hashed, role = user["username"], user["password_hash"], user["role"]
        if not isinstance(name, str) or not 1 <= len(name) <= 64 or not _USERNAME_RE.fullmatch(name):
            raise ValueError(f"bad account name: {name!r}"[:120])
        if not isinstance(role, str) or role not in VALID_ROLES or not isinstance(hashed, str) or not _BCRYPT.fullmatch(hashed):
            raise ValueError(f"bad role or password hash for account {name}")
        out[name] = {"username": name, "password_hash": hashed, "role": role}
    if not any(u["role"] == "superadmin" for u in out.values()):
        raise ValueError("the accounts name no superadmin: not adopted (it would lock every console out)")
    return [out[k] for k in sorted(out)]


def plan_users(wanted: list[dict], local: list[dict]) -> dict[str, list]:
    """What applying the shared accounts changes here. `local` rows: {username, password_hash, role, is_active, auth_provider}.
    add/update: account dicts; deactivate, end_sessions, skipped: names. A single sign-on account of the same name is left alone (skipped)."""
    have = {row["username"]: row for row in local}
    plan: dict[str, list] = {"add": [], "update": [], "deactivate": [], "end_sessions": [], "skipped": []}
    for user in wanted:
        row = have.get(user["username"])
        if row is None:
            plan["add"].append(user)
        elif row["auth_provider"] != "local":
            plan["skipped"].append(user["username"])
        elif (row["password_hash"], row["role"], row["is_active"]) != (user["password_hash"], user["role"], True):
            plan["update"].append(user)
            if row["password_hash"] != user["password_hash"]:
                plan["end_sessions"].append(user["username"])
    names = {user["username"] for user in wanted}
    for name, row in have.items():
        if name not in names and row["auth_provider"] == "local" and row["is_active"]:
            plan["deactivate"].append(name)
            plan["end_sessions"].append(name)
    return plan


def check_doc(doc) -> dict:
    """The shared document with the known sections and sane shapes; ValueError otherwise. Field-level rules are checked again on apply."""
    if (not isinstance(doc, dict) or not (set(SECTIONS) - set(OPTIONAL_SECTIONS) <= set(doc) <= set(SECTIONS))
            or len(json.dumps(doc)) > MAX_DOC_BYTES):
        raise ValueError("not a shared settings document")
    config, intent = doc["config"], doc["intent"]
    if (not isinstance(config, dict) or not {"edge_routers", "partners"} <= set(config) <= set(CONFIG_KEYS)      # older code has no share_keys
            or not all(isinstance(config[k], list) and all(isinstance(v, str) for v in config[k]) for k in config)):
        raise ValueError("bad config section")
    if not isinstance(intent, dict) or not isinstance(intent.get("version"), int) or not isinstance(intent.get("settings"), dict) or not isinstance(intent.get("canaries"), list):
        raise ValueError("bad intent section")
    if not isinstance(doc["release_rules"], list) or not isinstance(doc["signers"], str):
        raise ValueError("bad release rules or signers section")
    endpoints = doc["endpoints"]
    if not isinstance(endpoints, dict) or set(endpoints) != {"tak"} or not isinstance(endpoints["tak"], list) or not all(isinstance(r, dict) for r in endpoints["tak"]):
        raise ValueError("bad endpoints section")
    out = {**doc, "members": clean_members(doc["members"])}
    if "users" in doc:
        try:
            out["users"] = clean_users(doc["users"])
        except ValueError as exc:      # a bad account list is left out (the accounts stay as they are); the other sections still count
            del out["users"]
            out["refused"] = f"accounts not taken: {exc}"[:160]      # never a section: an incoming document cannot carry this key
    return out


def shared_rows(rows: list[dict]) -> list[dict]:
    """The part of the endpoint rows every gateway shares: the row without its own certificate file paths, sorted by name."""
    return sorted(({k: v for k, v in r.items() if k not in _LOCAL_ONLY_ROW_KEYS} for r in rows), key=lambda r: str(r.get("name")))


def merge_rows(shared: list[dict], local: list[dict]) -> list[dict]:
    """The shared rows, each checked like a WebUI entry, keeping this gateway's own certificate paths for a row it already has. ValueError on a bad row."""
    from .tak_servers import TakIn
    mine = {r.get("name"): r for r in local}
    out = []
    for row in shared:
        clean = TakIn(**row).model_dump()
        clean.update({k: mine[clean["name"]][k] for k in _LOCAL_ONLY_ROW_KEYS if k in mine.get(clean["name"], {})})
        out.append(clean)
    return out


# ---- state file -----------------------------------------------------------------------------------------------------------------------

def read_state(path: Path | None = None) -> dict:
    try:
        value = json.loads((path or STATE_PATH).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(state: dict, path: Path | None = None, mode: int = stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP) -> None:
    path = path or STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".gateway-sync.", dir=str(path.parent), text=True)
    try:
        os.fchmod(fd, mode)                                                # default: group efdi: the native services read the member list (feed_lease.members)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


# ---- what this gateway cannot hold ----------------------------------------------------------------------------------------------------
# A single sign-on account of the same name, a C2 target this gateway does not have: the group's account or rule is not here, and that must
# never read as "removed here". It is kept aside (with password hashes, so in a file of its own, owner only) and stays part of this
# gateway's document until something changes it here.

def _kept_path() -> Path:
    return STATE_PATH.with_name("gateway-sync-kept.json")


def read_kept() -> list[dict]:
    try:
        value = json.loads(_kept_path().read_text(encoding="utf-8"))
        return value if isinstance(value, list) else []
    except (OSError, ValueError):
        return []


def write_kept(kept: list[dict]) -> None:
    write_state(kept, _kept_path(), mode=stat.S_IRUSR | stat.S_IWUSR)


def cannot_hold(wanted: dict, here: dict) -> list[dict]:
    """The accounts and release rules of `wanted` that are not here as they are, right after applying it."""
    have = _items(here)
    return [{"section": key[0], "key": key[1], "value": value, "here": _print(have[key]) if key in have else None, "at": at}
            for section in ("users", "release_rules") for at, (key, value) in enumerate((k, v) for k, v in _items(wanted).items() if k[0] == section)
            if key not in have or _print(have[key]) != _print(value)]


def with_kept(doc: dict) -> dict:
    """This gateway's document: what is here, and the group's version of what could not be applied, while it is unchanged here."""
    kept = read_kept()
    if not kept:
        return doc
    have, out, still = _items(doc), {**doc}, []
    for entry in kept:
        key = (entry["section"], entry["key"])
        if (_print(have[key]) if key in have else None) != entry["here"]:
            continue                                 # changed here since: a real edit
        still.append(entry)
        rows = list(out.get(entry["section"]) or [])
        at = next((i for i, row in enumerate(rows) if _items_key(entry["section"], row) == entry["key"]), None)
        if at is None:
            rows.insert(entry["at"], entry["value"])
        else:
            rows[at] = entry["value"]
        out[entry["section"]] = sorted(rows, key=lambda u: u["username"]) if entry["section"] == "users" else rows
    if len(still) != len(kept):
        write_kept(still)
    return out


# ---- this gateway's own document --------------------------------------------------------------------------------------------------------

def my_name() -> str:
    from .edge_control import _identity
    _, chain = _identity()
    leaf = x509.load_pem_x509_certificates(chain)[0]
    return str(leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value)


async def local_users(db: AsyncSession) -> list[dict]:
    """This gateway's active local accounts as the shared section (single sign-on accounts follow the identity provider, not the sync)."""
    from sqlalchemy import select
    from .models import AdminUser
    rows = (await db.execute(select(AdminUser).where(AdminUser.auth_provider == "local", AdminUser.is_active.is_(True)))).scalars()
    return sorted(({"username": r.username, "password_hash": r.password_hash, "role": r.role} for r in rows), key=lambda u: u["username"])


async def apply_users(db: AsyncSession, users: list[dict]) -> list[str]:
    """Make the local accounts match the shared ones (`plan_users`); the caller commits. Returns the names left alone, as errors."""
    from sqlalchemy import select, update
    from .models import AdminUser, RefreshToken
    rows = {r.username: r for r in (await db.execute(select(AdminUser))).scalars()}
    plan = plan_users(users, [{"username": r.username, "password_hash": r.password_hash, "role": r.role, "is_active": r.is_active,
                               "auth_provider": r.auth_provider} for r in rows.values()])
    for user in plan["add"]:
        db.add(AdminUser(**user, created_by="gateway-sync"))
    for user in plan["update"]:
        row = rows[user["username"]]
        if row.password_hash != user["password_hash"]:
            row.failed_logins, row.locked_until = 0, None
        row.password_hash, row.role, row.is_active = user["password_hash"], user["role"], True
    for name in plan["deactivate"]:
        rows[name].is_active = False
    if plan["end_sessions"]:
        ended = [rows[name].id for name in plan["end_sessions"]]
        await db.execute(update(RefreshToken).where(RefreshToken.user_id.in_(ended)).values(revoked=True))
    return [f"users: {name} is a single sign-on account here: left alone" for name in plan["skipped"]]


async def local_doc(db: AsyncSession, state: dict) -> dict:
    from . import release_rules, router_config, tak_servers
    from .fleet_intent import load_intent
    from .release_signers import read_signers
    try:
        fields = router_config.read_fields()
        config = {k: sorted(getattr(fields, k)) for k in CONFIG_KEYS}
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        config = {k: [] for k in CONFIG_KEYS}
    intent = await load_intent(db)
    return {
        "members": clean_members(state.get("members") or []),
        "config": config,
        "intent": {k: intent[k] for k in ("version", "settings", "release", "canaries", "wave_pct", "min_confirm_pct")},
        "release_rules": release_rules._read(),
        "signers": read_signers(),
        "endpoints": {"tak": shared_rows(tak_servers.read_rows())},
        "users": await local_users(db),
    }


async def apply_doc(db: AsyncSession, doc: dict, mine: dict, state: dict) -> list[str]:
    """Make this gateway match `doc`, section by section; returns what could not be applied (the rest still is)."""
    from . import release_rules, router_access, router_apply, router_config
    from .fleet_intent import load_intent, save_intent
    from .release_signers import SIGNERS_PATH, _atomic, clean_signers, write_wanted
    errors: list[str] = []
    if "users" in doc and doc["users"] != mine.get("users"):          # no section (older code) is never an empty list
        # First, and a failure stops the adoption (retried next round): adopting the version with stale accounts here would let a later
        # local edit send them back to the group as newer, bringing back an account the group had deactivated.
        try:
            errors += await apply_users(db, doc["users"])
            await db.commit()
        except Exception:
            await db.rollback()
            raise
    state["members"] = doc["members"]
    if doc["release_rules"] != mine["release_rules"]:
        try:
            release_rules._write(doc["release_rules"])
        except Exception as exc:  # noqa: BLE001 - one section must not stop the others
            errors.append(f"release_rules: {exc}"[:200])
    if doc["signers"] != mine["signers"]:
        try:
            if doc["signers"].strip():
                _atomic(SIGNERS_PATH, clean_signers(doc["signers"]), stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
            elif SIGNERS_PATH.exists():
                SIGNERS_PATH.unlink()
        except (OSError, ValueError) as exc:
            errors.append(f"signers: {exc}"[:200])
    if doc["intent"] != mine["intent"]:
        try:
            current = await load_intent(db)
            changed_release = doc["intent"].get("release") != current.get("release")
            new = {**current, **doc["intent"]}
            if changed_release:
                new["state"], new["note"] = ("rolling" if new["release"] else "none"), ""
            await save_intent(db, new)
            write_wanted(new["release"], new["state"])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"intent: {exc}"[:200])
    if doc["endpoints"] != mine["endpoints"]:
        from . import tak_servers
        from .control import _control_async
        try:
            with tak_servers.LOCK:
                tak_servers.write_rows(merge_rows(doc["endpoints"]["tak"], tak_servers.read_rows()))
            await _control_async("/v1/endpoints/tak/reconcile", method="POST", timeout=30)
        except Exception as exc:  # noqa: BLE001 - the other settings must still be taken; a failed reconcile is redone by the agent's 60 s loop
            errors.append(f"endpoints/tak: {getattr(exc, 'detail', exc)}"[:200])
    if doc["config"] != mine["config"]:
        try:
            fields = router_config.read_fields()
            wanted = router_config.ConfigFields(**{**fields.model_dump(), **doc["config"]})
            from . import edge_removal, fleet_inventory
            wanted = edge_removal.with_removed(wanted)
            router_access.refuse_if_required(wanted)
            result = await asyncio.to_thread(router_apply.apply_rendered_config, router_config.render(wanted), wanted, restart_native=True,
                                             preserve_management=router_apply.requires_remote_link(wanted))
            if result["status"] in {"rejected", "rolled_back", "failed"}:
                errors.append(f"config: {result['status']} {result.get('error') or ''}"[:200])
            else:
                fleet_inventory.ask_now()
        except Exception as exc:  # noqa: BLE001 - HTTPException from the strict check included
            errors.append(f"config: {getattr(exc, 'detail', exc)}"[:200])
    return errors


# ---- talking to the other gateways -----------------------------------------------------------------------------------------------------

def _post(url: str, body: dict, ca_pem: str | None) -> dict:
    """None: do not check the certificate. Only for the question about the console CA: nothing secret in it, and the answer is signed."""
    request = urllib.request.Request(url.rstrip("/") + "/api/gateway-sync/fetch", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    context = ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl._create_unverified_context()  # noqa: S323
    with urllib.request.urlopen(request, timeout=TIMEOUT_S, context=context) as response:
        return json.loads(response.read(MAX_DOC_BYTES * 8))      # the document and the history of HISTORY documents


def ask(member: dict, body: dict, post=_post) -> dict:
    """One signed request to a member gateway and its signed answer, checked: signed by that member, for this gateway, fresh, not replayed.

    A console shows a certificate of the gateways' common CA, or one of its own CA (Caddy), which nobody else knows. The first time, and when that CA
    changed, the member is asked for it: its signature says the CA is right. Settings and actions go only over a connection checked against it, so nobody in between can read them."""
    from .deploy_credentials import _ca_root
    from .edge_control import _identity
    me, name = my_name(), member["name"]
    key_pem, chain_pem = _identity()
    root_pem = _ca_root()

    def send(request: dict, ca_pem: str | None) -> dict:
        envelope = sign({**request, "target": name, "issued_at": time.time(), "counter": _counter()}, key_pem, chain_pem)
        answer = post(member["url"], envelope, ca_pem)
        key = f"from:{request['action']}:{name}"
        payload = verify(answer, root_pem=root_pem, signers={name}, target=me, last_counter=int(_LAST_COUNTER.get(key, 0)), now=time.time())
        _LAST_COUNTER[key] = payload["counter"]
        return payload

    try:
        return send(body, root_pem.decode() + "\n" + _CONSOLE_CA.get(name, ""))
    except urllib.error.URLError as exc:
        if not isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise
    _CONSOLE_CA[name] = str(send({"action": "console-ca"}, None)["pem"])
    return send(body, root_pem.decode() + "\n" + _CONSOLE_CA[name])


def _console_ca() -> str:
    """The CA certificate of this gateway's own console."""
    with urllib.request.urlopen(_CADDY_CA_URL, timeout=TIMEOUT_S) as response:
        return str(json.loads(response.read(MAX_DOC_BYTES))["root_certificate"])


def authorize_member(envelope: dict, members: list, me: str, root_pem: bytes, now: float | None = None) -> tuple[str, dict]:
    """Who sent this request: a listed member (not this gateway) whose certificate signed it for this gateway, fresh and not replayed. CommandError otherwise."""
    names = {m["name"] for m in members if m["name"].lower() != me.lower()}
    try:
        leaf = x509.load_pem_x509_certificates(str(envelope.get("chain", "")).encode())[0]
    except (ValueError, IndexError, AttributeError) as exc:
        raise CommandError("not a signed request") from exc
    caller = next(iter({str(a.value) for a in leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)} & names), None)
    if caller is None:
        raise CommandError("not a member gateway of this one")
    payload = verify(envelope, root_pem=root_pem, signers={caller}, target=me, last_counter=0, now=now)
    action = payload["action"]
    if action not in ACTIONS:
        raise CommandError("not a gateway request")
    key = f"to:{action}:{caller}"
    if payload["counter"] <= int(_LAST_COUNTER.get(key, 0)):
        raise CommandError("command was already used or is out of order")
    _LAST_COUNTER[key] = payload["counter"]
    return caller, payload


async def sync_once(now: float | None = None, post=_post) -> dict:
    """One round: note a local edit, ask every other member, adopt the newest. Returns the state (also written)."""
    now = time.time() if now is None else now
    state = read_state()
    me = my_name()
    async with SessionLocal() as db:
        seen = _WRITES["count"]
        mine = with_kept(await local_doc(db, state))
        if not state.get("joining") and not state.get("failed"):
            note_local_change(state, mine, me)
        last = state.setdefault("last", {})
        for member in [m for m in mine["members"] if m["name"].lower() != me.lower()]:
            name = member["name"]
            try:
                payload = await asyncio.to_thread(ask, member, {"action": "sync"}, post)
                note_member(state, name, payload)
                theirs = (int(payload["version"]), str(payload["origin"]))
                last[name] = {"at": int(now), "ok": True, "version": theirs[0], "origin": theirs[1]}
                if payload.get("joining"):
                    last[name]["note"] = "it is joining or applying a change: nothing to take from it yet"
                    continue
                joining = bool(state.get("joining"))          # joining: the first member document that names this gateway, whatever its version
                if not joining and not newer(theirs, (int(state.get("version", 0)), str(state.get("origin", "")))):
                    continue
                failed = state.get("failed") or {}
                again = [failed.get("version"), failed.get("origin")] == list(theirs)
                # Not every round, and never an older document in between: taking that one would forget the failure and start over.
                if (again and now < float(failed.get("retry_at", 0))) or (
                        failed and not again and not newer(theirs, (int(failed["version"]), str(failed["origin"])))):
                    last[name]["note"] = "not fully applied here, tried again later"
                    continue
                doc = check_doc(payload["doc"])
                refused = doc.pop("refused", "")
                doc["config"] = {**mine["config"], **doc["config"]}      # what older code does not carry stays as it is here
                if not any(m["name"].lower() == me.lower() for m in doc["members"]):
                    last[name]["note"] = "their member list does not name this gateway: not adopted"
                    continue
                if joining and "users" not in doc:        # a join that ends without the accounts would leave the installer defaults to win later
                    last[name]["note"] = refused or "it runs older code (no accounts): update it before this gateway can join"
                    continue
                if refused:
                    last[name]["note"] = refused
                # What only this gateway changed since the last document both had is kept. Not while joining (the group's settings replace
                # these) and not over a half-applied document (its leftovers would go to the group).
                base = None if joining or failed else common_base(state.get("history"), payload.get("history"))
                if base is None:
                    wanted, lost = doc, differing(mine, doc)
                    # This gateway's own edit loses: keep it to be redone. While a failed document waits, an edit made here is not counted as a
                    # version, so it shows only as a changed digest.
                    edited = digest(mine) != failed["digest"] if failed else state.get("origin") == me and int(state.get("version", 0)) > 0
                else:
                    wanted, lost = merge(base, mine, doc)
                    wanted, edited = check_doc(wanted), True
                # No await from here to the mark: a save either shows here or is refused by guard_writes.
                if _WRITES["active"] or _WRITES["count"] != seen:
                    last[name]["note"] = "settings are being saved here: taken at the next round"
                    continue
                _APPLYING.append(name)
                try:
                    if lost and not joining and edited:
                        kept = {**mine, "users": [{k: v for k, v in u.items() if k != "password_hash"} for u in mine.get("users") or []]}
                        state["overridden"] = ([{"at": int(now), "by": theirs[1], "version": theirs[0], "sections": lost, "doc": kept}] + list(state.get("overridden") or []))[:5]
                        await write_audit(db, None, "gateway_sync_overridden", f"by={theirs[1]} version={theirs[0]} sections={','.join(lost)}"[:300])
                    errors = await apply_doc(db, wanted, mine, state)
                    here = await local_doc(db, state)
                    if all(e.startswith("users: ") for e in errors):
                        kept = cannot_hold(wanted, here)
                        if kept != read_kept():
                            write_kept(kept)
                    mine = with_kept(here)
                finally:
                    _APPLYING.clear()
                state["errors"] = errors
                # A name left alone (apply_users) is a note. Anything else means a part of the group's settings is missing here, perhaps a router
                # the group has cut: the version does not count as taken, it is tried again, and until then this gateway gives its settings to nobody.
                if any(not e.startswith("users: ") for e in errors):
                    tries = int(failed.get("tries", 0)) + 1 if again else 1
                    state["failed"] = {"version": theirs[0], "origin": theirs[1], "tries": tries, "digest": digest(mine),
                                       "retry_at": now + min(RETRY_S * 2 ** min(tries - 1, 10), RETRY_MAX_S)}
                    last[name]["note"] = "not fully applied here, tried again later"
                    if not again:
                        await write_audit(db, None, "gateway_sync_incomplete", f"from={name} version={theirs[0]} origin={theirs[1]} {errors[0]}"[:300])
                    continue
                state.pop("joining", None)
                state.pop("failed", None)
                state.update(version=theirs[0], origin=theirs[1], digest=digest(mine))
                add_history(state, payload.get("history") or [])
                remember(state, theirs[0], theirs[1], doc)
                if wanted != doc:                           # something of this gateway is in it: a newer document, for the others to take
                    state.update(version=theirs[0] + 1, origin=me)
                    remember(state, state["version"], me, mine)
                await write_audit(db, None, "gateway_sync_joined" if joining else "gateway_sync_adopted",
                                  f"from={name} version={theirs[0]} origin={theirs[1]} sections={','.join(lost)}" + (f" errors={len(errors)}" if errors else ""))
            except Exception as exc:  # noqa: BLE001 - one unreachable or misbehaving gateway must not stop the round; nothing is changed by a failed read
                last[name] = {"at": int(now), "ok": False, "error": f"{type(exc).__name__}: {exc}"[:160]}
    write_state(state)
    return state


async def run_gateway_sync() -> None:
    from . import edges_from_git
    await asyncio.sleep(random.uniform(10, 30))
    while True:
        try:
            await edges_from_git.take()
        except Exception as exc:  # noqa: BLE001 - the loop must survive anything
            print(f"edges-from-git: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
        try:
            if read_state().get("members"):
                await sync_once()
        except Exception as exc:  # noqa: BLE001 - as above
            print(f"gateway-sync: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
        await asyncio.sleep(INTERVAL_S * random.uniform(0.8, 1.2))


# ---- API ------------------------------------------------------------------------------------------------------------------------------

@router.post("/fetch")
async def fetch(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Called by another gateway: answered only to a listed member whose request is signed with that member's certificate. Not a WebUI login."""
    from .deploy_credentials import _ca_root
    from .edge_control import _identity
    rate_limit(request, "gateway-sync", per_minute=60)
    response.headers["Cache-Control"] = "no-store"
    raw = await request.body()
    if len(raw) > 32 * 1024:
        raise HTTPException(status_code=413, detail="too large")
    state, me = read_state(), my_name()
    try:
        envelope = json.loads(raw)
        if not isinstance(envelope, dict):
            raise CommandError("not a signed request")
        caller, payload = authorize_member(envelope, state.get("members") or [], me, _ca_root())
    except (ValueError, CommandError) as exc:
        raise HTTPException(status_code=403, detail=str(exc) if isinstance(exc, CommandError) else "not a signed request") from exc
    key_pem, chain_pem = _identity()
    answer = {"action": payload["action"], "target": caller, "issued_at": time.time(), "counter": _counter()}
    if payload["action"] == "console-ca":
        try:
            return sign({**answer, "pem": await asyncio.to_thread(_console_ca)}, key_pem, chain_pem)
        except (OSError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=503, detail="the console's certificate authority cannot be read") from exc
    if payload["action"] == "status":
        return sign({**answer, "status": await local_status(db)}, key_pem, chain_pem)
    if payload["action"] == "act":
        op = payload.get("op")
        if op not in OPS:
            raise HTTPException(status_code=400, detail="unknown fleet action")
        result = await local_action(op)
        await write_audit(db, None, "gateway_fleet_action_received", f"from={caller} op={op} by={payload.get('by') or '?'}"[:300])
        return sign({**answer, "result": result}, key_pem, chain_pem)
    body, changed = sync_answer(state, await local_doc(db, state), me)
    if changed:
        write_state(state)
    return sign({**answer, **body}, key_pem, chain_pem)


def sync_answer(state: dict, mine: dict, me: str) -> tuple[dict, bool]:
    """What this gateway gives a member that asks for its settings, and whether the state changed. A joining gateway gives nothing (version 0,
    no document), so a member never takes its installer defaults for the group's settings; nor does one that could not apply all of them, or
    is applying one right now (the half-done settings would count as its own change)."""
    if state.get("joining") or state.get("failed") or _APPLYING:
        return {"version": 0, "origin": "", "joining": True, "doc": None}, False
    mine = with_kept(mine)
    changed = note_local_change(state, mine, me)
    return {"version": int(state.get("version", 0)), "origin": str(state.get("origin", me)), "doc": mine, "behind_t2": True, "t2_names": True,
            "history": state.get("history") or []}, changed


def note_member(state: dict, name: str, payload: dict) -> None:
    """What a member's last answer says it understands. Kept while it is silent; older code never says it (v0.2.0 knows a T2 only as inter<N>)."""
    state.setdefault("knows_t2_names", {})[name] = payload.get("t2_names") is True


def members_without_behind() -> list[str]:
    """Members not known to understand routers behind a T2: older code would give such a router a certificate subject of its own."""
    state = read_state()
    others = [m["name"] for m in state.get("members") or []]
    if others:
        me = my_name().lower()
        others = [n for n in others if n.lower() != me and not (state.get("knows_t2_names") or {}).get(n)]
    return others


class MembersIn(BaseModel):
    members: list[dict]
    join: bool | None = None       # needed the first time: True = take the group's settings and accounts, False = this gateway starts the group


def _members() -> list:
    return read_state().get("members") or []


@router.get("")
async def status(_=Depends(require_role("admin", "superadmin"))):
    state = read_state()
    try:
        me = my_name()
    except Exception:  # noqa: BLE001 - no identity yet: the page still loads
        me = ""
    return {"me": me, "members": state.get("members") or [], "loaded_version": version_of(state.get("members") or []), "version": int(state.get("version", 0)), "origin": state.get("origin", ""),
            "joining": bool(state.get("joining")), "last": state.get("last") or {}, "errors": state.get("errors") or [],
            "overridden": [{k: o[k] for k in ("at", "by", "version", "sections")} for o in state.get("overridden") or []]}


@router.put("/members", dependencies=[Depends(unchanged_since_load(_members))])
async def put_members(body: MembersIn, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    try:
        members = clean_members(body.members)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state = read_state()
    if members and not state.get("members") and body.join is None:
        raise HTTPException(status_code=400, detail="first list on this gateway: say whether it joins an existing group (its settings and accounts "
                                                    "are replaced by the group's) or starts one (join: true or false)")
    if body.join and members:
        state["joining"] = True
        state.pop("history", None)          # the group's documents replace this one's: nothing to merge
        if read_kept():
            write_kept([])
    elif body.join is False or not members:
        state.pop("joining", None)
    state.pop("failed", None)                 # saving the list also tries a failed document again at once
    state["members"] = members
    write_state(state)
    await write_audit(db, actor.id, "gateway_sync_members_set", ("members=" + ",".join(m["name"] for m in members))[:240] + f" join={body.join}")
    return {"members": members, "joining": bool(state.get("joining"))}


# ---- the gateway fleet: status of every member and actions on any of them --------------------------------------------------------------

def lease_holders(keys: list[str], prefix: str) -> dict[str, dict[str, str]]:
    """{kind: {target: holder}} from live lease tokens `<prefix>/_lease/<kind>/<target>/<prio>-<name>`: the lowest candidate holds (feed_lease.holder)."""
    best: dict[tuple[str, str], str] = {}
    head = prefix.strip("/") + "/_lease/"
    for key in keys:
        if not key.startswith(head):
            continue
        parts = key[len(head):].split("/")
        if len(parts) != 3 or "-" not in parts[2]:
            continue
        slot = (parts[0], parts[1])
        if slot not in best or parts[2] < best[slot]:
            best[slot] = parts[2]
    out: dict[str, dict[str, str]] = {}
    for (kind, target), candidate in best.items():
        out.setdefault(kind, {})[target] = candidate.split("-", 1)[1]
    return out


def _lease_keys(prefix: str) -> list[str]:
    from .local_zenoh import open_local_session
    session = open_local_session()
    try:
        return [str(reply.ok.key_expr) for reply in session.liveliness().get(prefix.strip("/") + "/_lease/**", timeout=2) if reply.ok is not None]
    finally:
        session.close()


def _days_left(path: str) -> float | None:
    try:
        end = x509.load_pem_x509_certificate(Path(path).read_bytes()).not_valid_after_utc
    except (OSError, ValueError):
        return None
    return round((end.timestamp() - time.time()) / 86400, 1)


def _router_up() -> bool:
    from .local_zenoh import local_connection_details
    endpoint = local_connection_details()[0]
    host, _, port = endpoint.split("/", 1)[-1].rpartition(":")
    try:
        with socket.create_connection((host.strip("[]"), int(port)), timeout=1):
            return True
    except (OSError, ValueError):
        return False


async def _control_or(default: dict, path: str) -> dict:
    from .control import _control_async
    try:
        return await _control_async(path)
    except Exception:  # noqa: BLE001 - a stopped control agent shows as missing figures, not a failed view
        return default


async def local_status(db: AsyncSession) -> dict:
    """This gateway's line in the fleet view. Names, versions and numbers only: no keys, tokens, URLs with secrets or addresses beyond the console URL."""
    from . import router_config
    from .fleet_intent import load_intent
    from .pki import _policy_signer_expiry
    state = read_state()
    try:
        me = my_name()
    except Exception:  # noqa: BLE001 - no identity yet: still report the rest
        me = ""
    intent = await load_intent(db)
    follow = await _control_or({}, "/v1/release-follow")
    runtime = await _control_or({}, "/v1/runtime")
    selected = set(runtime.get("selected_services") or [])
    services = [s for s in runtime.get("services") or [] if s.get("name") in selected]
    up = sum(1 for s in services if s.get("running"))
    try:
        usage = shutil.disk_usage(str(STATE_PATH.parent))
        disk_pct = round(100 * usage.used / usage.total, 1)
    except OSError:
        disk_pct = None
    prefix = router_config.prefix().strip("/")
    own = os.environ.get("PARTNER_NAMESPACE", "")
    try:
        _live = router_config.read_fields()
        own = _live.partner_namespace or own
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    try:
        holders = lease_holders(await asyncio.to_thread(_lease_keys, prefix), prefix)
    except Exception:  # noqa: BLE001 - no router session: the lease columns stay empty
        holders = {}
    release = intent.get("release")
    current = follow.get("current") or ""
    return {
        "name": me, "root": f"{prefix}/{own}".strip("/"), "version": os.environ.get("APP_VERSION", "unknown"),
        "release": release, "current": current, "on_release": (current == release) if release else None,
        "services_up": up, "services_down": len(services) - up, "router": await asyncio.to_thread(_router_up), "disk_pct": disk_pct,
        "cert_days": _days_left(os.path.join(router_config.ROUTER_TLS_DIR, "pod-cert.pem")), "signer_days": _policy_signer_expiry()["days_left"],
        "sync_version": int(state.get("version", 0)), "sync_origin": str(state.get("origin", "")),
        "feeds": sorted(t for t, h in holders.get("c2-feeder", {}).items() if h == own),
        "translates": sorted(t for t, h in holders.get("translate", {}).items() if h == own),
        "at": int(time.time()),
    }


async def local_action(op: str) -> dict:
    """Run a fleet action on this gateway through its own control agent (the same calls the Gateways page makes for this gateway)."""
    from . import router_apply
    from .control import _control_async
    if op in ("now", "rollback", "os"):
        return await _control_async("/v1/release-follow", method="POST", body={"action": op})
    if op == "health":
        return await _control_async("/v1/health-check", method="POST", body={})
    if op == "restart":
        task = asyncio.get_running_loop().run_in_executor(None, router_apply.restart_native_processes)       # minutes: answered now, runs on
        task.add_done_callback(lambda t: print(f"gateway fleet restart: failures={t.result() if not t.exception() else t.exception()}", flush=True))
        return {"started": True}
    raise ValueError("unknown fleet action")


@router.get("/fleet")
async def fleet(db: AsyncSession = Depends(get_db), _=Depends(require_role("admin", "superadmin"))):
    """Every member's status, asked from this gateway; works the same from any member (no main gateway). A member that does not answer is shown down."""
    state = read_state()
    try:
        me = my_name()
    except Exception:  # noqa: BLE001
        me = ""
    members = clean_members(state.get("members") or [])
    own = {**await local_status(db), "self": True, "reachable": True}

    async def one(member: dict) -> dict:
        if member["name"].lower() == me.lower():
            return {**own, "url": member["url"]}
        last = (state.get("last") or {}).get(member["name"]) or {}
        try:
            payload = await asyncio.to_thread(ask, member, {"action": "status"})
            return {**payload["status"], "name": member["name"], "url": member["url"], "self": False, "reachable": True}
        except Exception as exc:  # noqa: BLE001 - a member that is down is a row, not an error
            return {"name": member["name"], "url": member["url"], "self": False, "reachable": False,
                    "error": f"{type(exc).__name__}: {exc}"[:160], "last_seen": last.get("at") if last.get("ok") else None}

    rows = await asyncio.gather(*(one(m) for m in members)) if members else [own]
    return {"me": me, "gateways": list(rows), "busy": sorted(_BUSY), "ops": list(OPS)}


class FleetActionIn(BaseModel):
    op: str


@router.post("/fleet/{name}/action")
async def fleet_action(name: str, body: FleetActionIn, actor=Depends(require_role("superadmin")), db: AsyncSession = Depends(get_db)):
    """Order a fleet action on one gateway (this one or a member), one at a time per gateway; audited here and on the target."""
    if body.op not in OPS:
        raise HTTPException(status_code=400, detail="op must be one of " + ", ".join(OPS))
    me = my_name()
    member = next((m for m in clean_members(read_state().get("members") or []) if m["name"].lower() == name.lower()), None)
    is_me = name.lower() == me.lower()
    if member is None and not is_me:
        raise HTTPException(status_code=404, detail="not a member gateway")
    if name.lower() in _BUSY:
        raise HTTPException(status_code=409, detail="an action on this gateway is still running")
    _BUSY.add(name.lower())
    try:
        if is_me:
            result = await local_action(body.op)
        else:
            result = (await asyncio.to_thread(ask, member, {"action": "act", "op": body.op, "by": actor.username}))["result"]
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - unreachable or refusing member: say so, change nothing here
        await write_audit(db, actor.id, "gateway_fleet_action_failed", f"target={name} op={body.op} error={type(exc).__name__}"[:300])
        raise HTTPException(status_code=502, detail=f"{name} did not take the action: {exc}"[:300]) from exc
    finally:
        _BUSY.discard(name.lower())
    await write_audit(db, actor.id, "gateway_fleet_action", f"target={name} op={body.op}")
    return {"target": name, "op": body.op, "result": result}
