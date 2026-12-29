"""Where each source's tracks may go on: the rules the TAK and SitaWare layers read.

A source (the `_src` of a track, matched as a prefix, the longest wins) can be limited to some of the C2 systems. A source with no rule
goes everywhere, as before; a rule with no C2 system holds the source back from all of them. The layers read the file this page
writes (protocols/vendors/random/release_rules.py) and check it for every new sample; every change is written to the audit log.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .deps import require_role, write_audit
from .save_guard import unchanged_since_load, version_of

router = APIRouter(prefix="/api/release-rules", tags=["release-rules"])

_DIR = Path(os.environ.get("EFDI_RELEASE_DIR", "/integrations/release"))
_FILE = "rules.json"
C2_SYSTEMS = ("tak", "sitaware", "partner")      # fixed targets; "partner" is the legacy single out target
_TARGETS = "out-targets.json"            # the relay's out targets (compose/bridges/vendors/random/relay_out.py): each adds the release name "out-<name>"


def systems() -> list[str]:
    """Every name a rule may list: the fixed ones plus one per out target of the relay."""
    names = list(C2_SYSTEMS)
    try:
        for t in json.loads((_DIR / _TARGETS).read_text(encoding="utf-8")).get("targets", []):
            name = str(t.get("release") or "out-" + str(t["name"]).strip().lower())
            if re.fullmatch(r"[a-z0-9-]{1,40}", name) and name not in names:
                names.append(name)
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    return names
_MAX_RULES = 100


AFFILIATIONS = ("friendly", "hostile", "neutral", "unknown")


class Rule(BaseModel):
    source: str
    to: list[str]
    affiliation: str = ""           # empty = every affiliation of the source

    @field_validator("affiliation")
    @classmethod
    def _affiliation(cls, v: str) -> str:
        v = v.lower()
        if v and v not in AFFILIATIONS:
            raise ValueError(f"affiliation is empty or one of {', '.join(AFFILIATIONS)}")
        return v

    @field_validator("source")
    @classmethod
    def _source(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9:._-]{1,120}", v):
            raise ValueError("a source is 1-120 characters of letters, digits and : . _ -")
        return v

    @field_validator("to")
    @classmethod
    def _to(cls, v: list[str]) -> list[str]:
        bad = sorted(set(v) - set(systems()))
        if bad:
            raise ValueError(f"unknown C2 system {bad}; use {', '.join(systems())}")
        return sorted(set(v))


class Rules(BaseModel):
    rules: list[Rule]

    @field_validator("rules")
    @classmethod
    def _rules(cls, v: list[Rule]) -> list[Rule]:
        if len(v) > _MAX_RULES:
            raise ValueError(f"at most {_MAX_RULES} rules")
        if len({(r.source, r.affiliation) for r in v}) != len(v):
            raise ValueError("each source and affiliation may have one rule")
        return v


def _read() -> list[dict]:
    try:
        raw = json.loads((_DIR / _FILE).read_text(encoding="utf-8")).get("rules", [])
        return [{"source": r["source"], "affiliation": r.get("affiliation", ""), "to": [c for c in r.get("to", []) if c in systems()]} for r in raw]
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return []


def _write(rules: list[dict]) -> None:
    handle, tmp = tempfile.mkstemp(dir=_DIR, prefix=".rules-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump({"rules": rules}, out)
        os.chmod(tmp, 0o644)
        os.replace(tmp, _DIR / _FILE)
    except OSError as exc:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise HTTPException(status_code=500, detail=f"cannot write {_DIR / _FILE}: {exc.strerror}") from exc


@router.get("")
async def list_rules(_=Depends(require_role("readonly", "admin", "superadmin"))):
    rules = _read()
    return {"rules": rules, "c2_systems": systems(), "loaded_version": version_of(rules)}


@router.put("", dependencies=[Depends(unchanged_since_load(lambda: _read()))])
async def set_rules(body: Rules, db: AsyncSession = Depends(get_db), actor=Depends(require_role("superadmin"))):
    if not _DIR.is_dir():
        raise HTTPException(status_code=500, detail=f"{_DIR} is missing: run scripts/install.sh or update.sh to create it")
    label = lambda r: r["source"] + (f" [{r['affiliation']}]" if r.get("affiliation") else "")
    before = {label(r): r["to"] for r in _read()}
    rules = [r.model_dump() for r in body.rules]
    _write(rules)
    after = {label(r): r["to"] for r in rules}
    changes = [f"{s} -> {','.join(after[s]) or 'nowhere'}" for s in after if before.get(s) != after[s]]
    changes += [f"{s} removed" for s in before if s not in after]
    await write_audit(db, actor.id, "release_rules", "; ".join(changes) or "unchanged")
    return {"rules": rules}
