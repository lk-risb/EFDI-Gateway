"""The gateway's route checks: the transformer's fabric.py loads this module when TRANSLATOR_CHECKS_MODULE=protocols.vendors.random.fusion_checks
(scripts/start.sh sets it). It adds the track-fusion checks (twin, echo, ghost, own_force from fusion.py) to the shared checks.py, so
the transformer/ folder stays byte-identical to what partners get."""

from __future__ import annotations

from translator import checks


def is_own_force_track(track: dict, echoes=None) -> bool:
    """A TAK user of this pod that SitaWare sends back (the gateway's fusion rule; fusion is loaded only when this is called)."""
    from protocols.vendors.random.fusion import is_own_force_track as rule
    return rule(track, echoes)


def make_stages(names, root: str, session, subscribe) -> tuple[dict, list]:
    """The checks a route can name (only those named are built), and the subscriptions they hold open."""
    stages, subs = {}, []
    if {"twin", "echo", "ghost", "own_force"} & set(names):
        from protocols.vendors.random.fusion import EchoFilter, GhostFilter, TwinFilter, is_own_force_track, subscribe_own
        echoes, ghosts, twins = EchoFilter(), GhostFilter(), TwinFilter()
        if {"echo", "own_force"} & set(names):
            subs = subscribe_own(session, root, echoes, subscribe)   # the ids this pod publishes
        stages.update({
            "twin": twins.is_twin,                           # the same aircraft sent again under a non-ICAO id
            "echo": echoes.is_echo,                          # a partner's copy of one of our own sensors
            "own_force": lambda r: is_own_force_track(r, echoes),   # a TAK user of this pod that SitaWare sends back
            "ghost": lambda r: bool(r.get("icao24")) and ghosts.is_ghost(r["icao24"], r.get("callsign"), registration=r.get("registration")),
        })
    rest = [n for n in names if n not in stages]
    stages.update(checks.make_stages(rest, root, session, subscribe)[0])   # cap_inactive (CAP_ACTIVE_ONLY, default on) and the rest
    return stages, subs


def make_transforms(names, root: str, session) -> dict:
    """The transforms a route can name: this pod's own policy. None of its own yet beyond the shared pass-through set."""
    return checks.make_transforms(names, root, session)
