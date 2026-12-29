"""An edge router that is taken off the Edge routers list must stop sending.

The access list alone stops only a router that is linked to this gateway. One behind a T2 has no link here: the T2 would go on passing its data to T1. So the
gateway remembers whom it removed (`removed_edges`, in the running router config like the list itself), its router refuses their data, and every inventory
round sends them a signed `hold`: the edge then sends no sensor data until a gateway commands it again, which happens when it is approved again.

Every round, not once: the router can be off now, and another gateway that still lists it opens it with each status it asks for.
Never "hold whoever is not on my list": a new gateway with an empty list would silence every edge router.
"""

from __future__ import annotations

import asyncio

from . import router_config
from .router_access import behind, identity

SOON_TRIES = 5      # rounds that follow each other quickly after a removal: this gateway's own router restarts with the new list first
_seen: dict[str, dict] = {}      # root -> {"tries", "confirmed", "problem"}; after a restart of the console the next round fills it again


def _live() -> tuple[list[str], list[str]]:
    try:
        fields = router_config.read_fields()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return [], []
    return list(fields.edge_routers), list(fields.removed_edges)


def with_removed(fields: router_config.ConfigFields) -> router_config.ConfigFields:
    """`fields` with everybody remembered who is on the running list and not on the new one. What the caller says about it does not count."""
    listed, removed = _live()
    gone = [root for root in dict.fromkeys(removed + listed) if root not in fields.edge_routers]
    return fields.model_copy(update={"removed_edges": gone[-router_config.MAX_EDGE_ROUTERS:]})


def removed_names() -> set[str]:
    """By identity(). One that is listed again under another root is approved: its certificate name is the same."""
    listed, removed = _live()
    return {identity(root) for root in removed} - {identity(root) for root in listed}


def _targets(revoked: set[str]) -> list[str]:
    listed, removed = _live()
    return removed + [root for root in listed if identity(root) in revoked]


def is_removed(root: str) -> bool:
    return root in _live()[1]


async def hold_round(revoked: set[str], send) -> None:
    targets = _targets(revoked)
    for root in set(_seen) - set(targets):
        del _seen[root]
    gate = asyncio.Semaphore(5)

    async def one(root: str) -> None:
        async with gate:
            if root not in _targets(revoked):      # approved again since the round began
                return
            seen = _seen.setdefault(root, {"tries": 0, "confirmed": False, "problem": ""})
            try:
                answer = await send(root)
            except Exception:  # noqa: BLE001 - one router must not stop the round
                answer = None
        seen["tries"] += 1
        if answer and answer.get("ok"):
            opened_again = seen["confirmed"] and answer.get("was_open")
            seen["problem"] = f"{root} was removed here, but another gateway still lists it and lets it send: remove it there too" if opened_again else ""
            seen["confirmed"] = True
        elif not seen["confirmed"]:
            seen["problem"] = f"{root} was removed but has not confirmed that it stopped" + (f": remove it at {behind(root)} too (scripts/remove-edge.sh)" if behind(root) else "")

    await asyncio.gather(*(one(root) for root in targets))


def ask_again_soon() -> bool:
    return any(not seen["confirmed"] and seen["tries"] < SOON_TRIES for seen in _seen.values())


def suspects() -> list[str]:
    return [root for root, seen in sorted(_seen.items()) if seen["problem"]]


def problems(alive: set[str]) -> list[str]:
    """`alive`: the routers that are heard now. One that is silent is off or cut off, which is what the removal wanted."""
    return [_seen[root]["problem"] for root in suspects() if root in alive]
