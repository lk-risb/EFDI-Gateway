"""The edge routers that the operator's git lets in, put onto the Edge routers list without a person.

A program on the host (not in this repository) writes their certificate names beside the router config, as a JSON list. A name becomes `<this gateway's prefix>/<name>`,
so no list can open another namespace. Only what changed since the last list that was taken here is done, all of it in one normal config apply: a new name is
added, a name that left is taken off (and told to stop, edge_removal.py). So a router approved by hand stays, and one that a person cut or revoked here
does not come back while the list still has it: the console says so. A name in the list belongs to git, whoever put the router on the Edge routers list first;
another gateway's settings can bring it before the list comes.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

from .db import SessionLocal
from .deps import write_audit
from .router_access import identity

WANTED = Path(os.environ.get("EFDI_EDGES_FROM_GIT_PATH", "/zenoh-config/edges-from-git.json"))
TAKEN = WANTED.with_name("edges-from-git.taken.json")      # what was done with it: the host program reads this answer
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,57}-edge")


def read_names() -> list[str] | None:
    """None: no list ever came. ValueError: not a list of certificate names."""
    try:
        names = json.loads(WANTED.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if (not isinstance(names, list) or not all(isinstance(n, str) and _NAME.fullmatch(n) for n in names)
            or len({n.lower() for n in names}) != len(names)):
        raise ValueError("a certificate name <name>-edge once each, nothing else")
    return names


def plan(names: list[str], before: list[str], listed: list[str], revoked: set[str]) -> tuple[list[str], list[str]]:
    """Names to add, and roots to take off."""
    have, old, now = {identity(root) for root in listed}, {n.lower() for n in before}, {n.lower() for n in names}
    return [n for n in names if n.lower() not in old | have | revoked], [root for root in listed if identity(root) in old - now]


async def take(now: float | None = None) -> None:
    """One look, from the loop of gateway_sync: never while a member's settings are being applied."""
    from . import config, gateway_sync, router_config
    from .fleet_registry import revoked_names
    now = time.time() if now is None else now
    before = gateway_sync.read_state(TAKEN)

    def say(**answer) -> None:
        if (answer := {"names": before.get("names", []), "left_out": before.get("left_out", []), "problem": "", **answer}) != before:
            gateway_sync.write_state(answer, TAKEN)
    try:
        names = read_names()
    except (OSError, ValueError) as exc:
        return say(problem=f"the list of edge routers from git cannot be used: {exc}"[:200])
    if names is None or gateway_sync.read_state().get("joining"):      # joining: the group's list replaces this one
        return
    revoked = await revoked_names()
    if gateway_sync._WRITES["active"]:      # no await from here to the mark, as in sync_once
        return
    try:
        fields = router_config.read_fields()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return say(problem="the router has no secured config yet, so no edge router from git is listed")
    new, gone = plan(names, before.get("names", []), fields.edge_routers, revoked)
    if new or gone:
        failed = before.get("failed") or {}
        again = failed.get("names") == names
        if again and now < failed["retry_at"]:
            return
        wanted = [root for root in fields.edge_routers if root not in gone] + [f"{fields.namespace_prefix.strip('/')}/{name}" for name in new]
        gateway_sync._APPLYING.append("git")
        try:
            async with SessionLocal() as db:
                fields = router_config.ConfigFields(**{**fields.model_dump(), "edge_routers": wanted})
                await config.put_config(fields, db=db, actor=SimpleNamespace(id=None))
                await write_audit(db, None, "edges_from_git", "; ".join(f"{what} the list: {', '.join(found)}" for what, found in (
                    ("on", new), ("off", [identity(root) for root in gone])) if found)[:300])
        except Exception as exc:  # noqa: BLE001 - HTTPException included. A try can restart the router twice: wait longer each time, as gateway_sync does
            tries = failed["tries"] + 1 if again else 1
            return say(problem=f"the edge routers from git are not listed: {getattr(exc, 'detail', exc)}"[:300],
                       failed={"names": names, "tries": tries, "retry_at": now + min(gateway_sync.RETRY_S * 2 ** min(tries - 1, 10), gateway_sync.RETRY_MAX_S)})
        finally:
            gateway_sync._APPLYING.clear()
    listed = {identity(root) for root in fields.edge_routers}
    say(names=names, left_out=[name for name in names if name.lower() not in listed])


def problems() -> list[str]:
    from .gateway_sync import read_state
    taken = read_state(TAKEN)
    out = [str(taken["problem"])] if taken.get("problem") else []
    if left_out := taken.get("left_out"):
        out.append(f"{', '.join(left_out)[:150]}: let in by git, but cut or revoked on this gateway. Take the line out of git, or list it here again")
    return out
