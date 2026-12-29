"""Tools around the router's access list (Router settings page): why a key is allowed or denied, a reason and an end date for every exception, a
widening/narrowing summary of a change before it is applied, and a "cut now" action for one partner or edge router.

Four tools on this gateway's own access list only (nothing here talks to NetBird or
the swarm routers). None of it enforces anything new: `why` reads the running config, the notes are advice (a lapsed or missing note is a
warning, never a refusal), the summary labels a change and `cut` is the existing config apply plus a typed confirmation and a reason.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timezone

import json5
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from . import config, release_rules, router_access, router_config
from .db import get_db
from .deps import require_role, write_audit
from .flow import key_matches
from .models import FleetRegistry

router = APIRouter(prefix="/api/config", tags=["config-tools"])

MESSAGES = ("put", "delete", "declare_subscriber", "query", "declare_queryable", "reply", "liveliness_token", "declare_liveliness_subscriber")
_NOTES_PATH = os.path.join(os.path.dirname(router_config.CONFIG_PATH), "exception-notes.json")
KINDS = ("partner", "upstream", "release")


def _live_raw() -> str:
    try:
        return router_config.read_text()
    except OSError as exc:
        raise HTTPException(status_code=404, detail=f"Config file not found at {router_config.CONFIG_PATH}") from exc


def _live_fields() -> "router_config.ConfigFields | None":
    try:
        return router_config.extract(_live_raw())
    except Exception:  # noqa: BLE001 - an unreadable or bootstrap config has nothing to compare with
        return None


# ---------------------------------------------------------------- 1. why is this key allowed or denied

def _subject_matches(subject: dict, name: str, link: str) -> bool:
    """Zenoh: every property a subject lists must match (one of its values), the properties together are an AND."""
    if subject.get("interfaces") or subject.get("usernames"):
        return False            # not known from a certificate name and a link type; never claimed as a match
    names, links = subject.get("cert_common_names"), subject.get("link_protocols")
    return (not names or name in names) and (not links or link in links) and bool(names or links)


def evaluate(access: dict, name: str, link: str, message: str, flow: str, key: str) -> dict:
    """What the access list decides for one certificate name, link type, message, flow and (concrete) key, and the rules that decide it.
    A matching deny wins over any allow; with no match the default permission applies."""
    subjects = {str(s.get("id")): s for s in access.get("subjects", [])}
    rules = {str(r.get("id")): r for r in access.get("rules", [])}
    hits = []
    for policy in access.get("policies", []):
        if not any(_subject_matches(subjects.get(str(s), {}), name, link) for s in policy.get("subjects", [])):
            continue
        for rule_id in policy.get("rules", []):
            rule = rules.get(str(rule_id))
            if rule and message in rule.get("messages", []) and flow in rule.get("flows", []) \
                    and any(key_matches(str(expr), key) for expr in rule.get("key_exprs", [])):
                hits.append({"rule": str(rule_id), "permission": rule.get("permission")})
    deny = [h for h in hits if h["permission"] == "deny"]
    allow = [h for h in hits if h["permission"] == "allow"]
    default = access.get("default_permission", "deny")
    if deny:
        return {"decision": "deny", "because": deny, "default": default}
    if allow:
        return {"decision": "allow", "because": allow, "default": default}
    return {"decision": default, "because": [], "default": default}


class WhyBody(BaseModel):
    cert_name: str = Field(min_length=1, max_length=200)
    key: str = Field(min_length=1, max_length=400)
    link: str = Field(default="tls", pattern="^(tls|quic|tcp)$")
    message: str | None = Field(default=None, max_length=40)


@router.post("/why")
async def why(body: WhyBody, _=Depends(require_role("admin", "superadmin"))):
    """For a certificate name and a key: allowed or denied, per message and direction, and which rule decides. Reads the RUNNING config.
    `ingress` is data coming into this router from that peer, `egress` is data this router sends to it."""
    try:
        access = json5.loads(_live_raw()).get("access_control") or {}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"The running config cannot be read: {exc}") from exc
    if not access.get("enabled", False):
        return {"enabled": False, "rows": [], "note": "Access control is off in the running config: everything is allowed."}
    if "*" in body.key or "$" in body.key:
        raise HTTPException(status_code=422, detail="Give a concrete key, without * or $ (for example xx/org/unit/peer-xx-demo/raw/ingest/x).")
    messages = [body.message] if body.message else ["put", "declare_subscriber", "query"]
    rows = [{"message": m, "flow": f, **evaluate(access, body.cert_name, body.link, m, f, body.key.strip("/"))}
            for m in messages for f in ("ingress", "egress")]
    return {"enabled": True, "default": access.get("default_permission", "deny"), "rows": rows,
            "note": "A router that has this certificate name would be judged like this. The link type decides which subjects match."}


# ---------------------------------------------------------------- 2. reason and end date for every exception

class Note(BaseModel):
    kind: str
    name: str = Field(min_length=1, max_length=200)
    reason: str = Field(default="", max_length=300)
    until: str = Field(default="", max_length=10)


def _notes() -> dict:
    try:
        with open(_NOTES_PATH, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_notes(notes: dict) -> None:
    handle, tmp = tempfile.mkstemp(dir=os.path.dirname(_NOTES_PATH), prefix=".notes-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(notes, out)
        os.chmod(tmp, 0o644)
        os.replace(tmp, _NOTES_PATH)
    except OSError as exc:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise HTTPException(status_code=500, detail=f"cannot write {_NOTES_PATH}: {exc.strerror}") from exc


def _exceptions(fields: "router_config.ConfigFields | None") -> list[tuple[str, str, str]]:
    """(kind, name, what it allows or limits) for every standing exception: a partner, an upstream limit, a release rule."""
    out = []
    if fields:
        for line in fields.partners:
            name, scope = router_access.split_partner(line)
            out.append(("partner", name, "read " + (", ".join(scope) if scope else "the whole data root")))
        for line in fields.upstream_limits:
            name = line.partition(":")[0].strip()
            out.append(("upstream", name, line.partition(":")[2].strip()))
    for rule in release_rules._read():
        label = rule["source"] + (f" [{rule['affiliation']}]" if rule.get("affiliation") else "")
        out.append(("release", label, "sent to " + (", ".join(rule["to"]) or "nowhere")))
    return out


def _state(note: dict, today: date) -> str:
    if not note.get("reason"):
        return "missing"
    until = note.get("until") or ""
    try:
        if until and date.fromisoformat(until) < today:
            return "lapsed"
    except ValueError:
        return "lapsed"
    return "ok"


def exception_rows(fields: "router_config.ConfigFields | None", today: date | None = None) -> list[dict]:
    today, notes = today or datetime.now(timezone.utc).date(), _notes()
    rows = []
    for kind, name, what in _exceptions(fields):
        note = notes.get(f"{kind}:{name}", {})
        rows.append({"kind": kind, "name": name, "what": what, "reason": note.get("reason", ""), "until": note.get("until", ""),
                     "by": note.get("by", ""), "state": _state(note, today)})
    return rows


def exception_warnings(fields: "router_config.ConfigFields | None") -> list[str]:
    rows = exception_rows(fields)
    out = [f"{r['kind']} {r['name']}: its end date {r['until']} has passed ({r['reason'] or 'no reason recorded'}). Remove it or extend it." for r in rows if r["state"] == "lapsed"]
    missing = [r["name"] for r in rows if r["state"] == "missing"]
    if missing:
        out.append(f"{len(missing)} exception(s) have no reason recorded: " + ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "") + ".")
    return out


@router.get("/exceptions")
async def exceptions(_=Depends(require_role("admin", "superadmin"))):
    return {"rows": exception_rows(_live_fields())}


@router.put("/exceptions")
async def set_exception(body: Note, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    if body.kind not in KINDS:
        raise HTTPException(status_code=422, detail=f"kind is one of {', '.join(KINDS)}")
    if body.until:
        try:
            date.fromisoformat(body.until)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="until is a date, YYYY-MM-DD, or empty") from exc
    if (body.kind, body.name) not in {(k, n) for k, n, _ in _exceptions(_live_fields())}:
        raise HTTPException(status_code=404, detail=f"There is no {body.kind} exception named {body.name}.")
    notes = _notes()
    notes[f"{body.kind}:{body.name}"] = {"reason": body.reason.strip(), "until": body.until, "by": getattr(actor, "username", "") or str(actor.id),
                                         "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _save_notes(notes)
    await write_audit(db, actor.id, "exception_note", f"{body.kind} {body.name}: until {body.until or 'no end date'}: {body.reason.strip()[:150]}")
    return {"rows": exception_rows(_live_fields())}


# ---------------------------------------------------------------- 3. does this change widen or narrow access

def _scope_widens(old: list[str], new: list[str]) -> bool:
    """An empty read scope is the whole data root; otherwise a prefix is covered when an old one is equal to it or a shorter parent."""
    if not old:
        return False
    if not new:
        return True
    return any(not any(n == o or n.startswith(o.removesuffix("**")) for o in old) for n in new)


def change_summary(old: "router_config.ConfigFields | None", new: "router_config.ConfigFields") -> dict:
    """{"widening": [...], "narrowing": [...]}: what this apply adds to or takes away from who may reach this gateway's data. A first config
    (nothing to compare with) says nothing."""
    if old is None:
        return {"widening": [], "narrowing": []}
    wide, narrow = [], []

    def names(items):
        return {str(i).strip().lower(): str(i).strip() for i in items}

    for label, before, after in (("edge router", names(old.edge_routers), names(new.edge_routers)),
                                 ("trusted peer", names(old.trusted_peers), names(new.trusted_peers)),
                                 ("gateway peer", names(router_access.split_gateway_peer(g)[0] for g in old.gateway_peers),
                                  names(router_access.split_gateway_peer(g)[0] for g in new.gateway_peers))):
        wide += [f"{label} {after[k]} added" for k in after.keys() - before.keys()]
        narrow += [f"{label} {before[k]} removed" for k in before.keys() - after.keys()]
    before = {router_access.split_partner(p)[0].lower(): router_access.split_partner(p) for p in old.partners}
    after = {router_access.split_partner(p)[0].lower(): router_access.split_partner(p) for p in new.partners}
    wide += [f"partner {after[k][0]} added (read-only, {'whole data root' if not after[k][1] else ', '.join(after[k][1])})" for k in after.keys() - before.keys()]
    narrow += [f"partner {before[k][0]} removed" for k in before.keys() - after.keys()]
    for k in before.keys() & after.keys():
        if _scope_widens(before[k][1], after[k][1]):
            wide.append(f"partner {after[k][0]}: read scope widened")
        elif before[k][1] != after[k][1]:
            narrow.append(f"partner {after[k][0]}: read scope narrowed")
    old_limits, new_limits = {item.strip() for item in old.upstream_limits}, {item.strip() for item in new.upstream_limits}
    wide += [f"upstream limit removed or loosened: {item}" for item in sorted(old_limits - new_limits)]
    narrow += [f"upstream limit added or tightened: {item}" for item in sorted(new_limits - old_limits)]
    return {"widening": sorted(wide), "narrowing": sorted(narrow)}


def changes_for(new: "router_config.ConfigFields") -> dict:
    return change_summary(_live_fields(), new)


# ---------------------------------------------------------------- 4. cut one partner or edge router now

class CutBody(BaseModel):
    kind: str = Field(pattern="^(partner|edge)$")
    name: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=5, max_length=300)
    confirm: str = Field(max_length=220)


@router.post("/cut")
async def cut(body: CutBody, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    """Take one partner or edge router off the access list now (the normal config apply, with its validation and rollback) and write down
    why. For an edge router the register entry is also revoked (final). Certificates stay valid until they lapse: removing them is a separate
    step on the CA."""
    if body.confirm != f"CUT {body.name}":
        raise HTTPException(status_code=422, detail=f"Type CUT {body.name} to confirm.")
    fields = _live_fields()
    if fields is None:
        raise HTTPException(status_code=409, detail="The running config cannot be read, so nothing can be removed from it.")
    wanted = body.name.strip().lower()
    if body.kind == "partner":
        keep = [p for p in fields.partners if router_access.split_partner(p)[0].lower() != wanted]
        update = {"partners": keep}
        found = len(keep) != len(fields.partners)
    else:
        keep = [r for r in fields.edge_routers if r.strip().lower() != wanted and router_access.identity(r) != wanted]
        update = {"edge_routers": keep}
        found = len(keep) != len(fields.edge_routers)
    if not found:
        raise HTTPException(status_code=404, detail=f"{body.name} is not on the {'Partners' if body.kind == 'partner' else 'Edge routers'} list.")
    result = await config.put_config(fields.model_copy(update=update), db=db, actor=actor)
    revoked = False
    if body.kind == "edge":
        from .fleet_registry import can_move
        row = await db.get(FleetRegistry, router_access.identity(wanted))
        if row is None:       # never registered (approved from the waiting list): without an entry it would be offered again as new
            row = FleetRegistry(name=router_access.identity(wanted), state="issued")
            db.add(row)
        if can_move(row.state, "revoked"):
            row.state, row.note, row.state_at = "revoked", f"cut: {body.reason.strip()}"[:300], datetime.now(timezone.utc)
            revoked = True
    await write_audit(db, actor.id, f"cut_{body.kind}", f"{body.name}: {body.reason.strip()[:200]}" + (", register entry revoked" if revoked else ""))
    return {"cut": body.name, "kind": body.kind, "register_revoked": revoked, "apply": {k: result.get(k) for k in ("status", "restarted", "native_process_restart_failures", "loaded_version", "replaced_version")}}
