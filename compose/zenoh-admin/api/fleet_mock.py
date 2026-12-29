"""A rehearsal fleet: simulated edge routers inside the gateway, so Fleet jobs, the Routers table, the canary rollout and its halting can be tried with no hardware.

Switched on only by the environment variable EFDI_FLEET_MOCK=<number of routers> (the dev preview sets it; a real gateway never does). The routers answer the same
commands as the real edge-control (status, restart, restart_pod, config, logs, exec, update, reboot) and PULL the fleet intent like the real ones. A few behave badly
on purpose so the safety rules show: one fails every update, one never answers, one has a clock that is minutes off, one is slow. Everything is in memory and
resets when the gateway restarts.
"""

from __future__ import annotations

import os
import time

from protocols.vendors.random import edge_commands

NAMES = [f"XX/MOCK/MOCK-{n:02d}-EDGE" for n in range(1, 100)]
UPDATE_TAKES_S = 8
FAILS_UPDATES, OFFLINE, SKEWED, SLOW = 7, 11, 9, 5          # router numbers with a fault


def count() -> int:
    try:
        return max(0, min(40, int(os.environ.get("EFDI_FLEET_MOCK", "0"))))
    except ValueError:
        return 0


def enabled() -> bool:
    return count() > 0


class MockRouter:
    def __init__(self, number: int, now: float):
        self.number, self.name = number, NAMES[number - 1]
        self.version, self.prior = "v1.0.0", None
        self.boot = self.pod_boot = now - 86400 * (1 + number % 9)
        self.services = ["edge-control", "edge-udp-ingress", "presence", "cert-renewer"]
        self.update = None                      # {"to","started","rc"}
        self.last_update, self.ledger = None, []
        self.intent = {"version": 0, "error": None}
        self.settings: dict[str, str] = {}

    def _settle(self, now: float) -> None:
        if self.update and now - self.update["started"] >= UPDATE_TAKES_S * (3 if self.number == SLOW else 1):
            to, rc = self.update["to"], (2 if self.number == FAILS_UPDATES and self.update["to"] != "rollback" else 0)
            if rc == 0:
                self.prior, self.version = self.version, (self.prior or "v1.0.0") if to == "rollback" else to
            self.last_update = {"state": "done", "to": to, "rc": rc, "at": int(now)}
            self.ledger.append({"ts": int(now), "action": "update", "ref": to, "state": "done" if rc == 0 else "failed", "rc": rc, "operator": "gateway"})
            self.update = None

    def status(self, now: float) -> dict | None:
        if self.number == OFFLINE:
            return None
        self._settle(now)
        shown = {"state": "running", "to": self.update["to"], "at": int(self.update["started"])} if self.update else self.last_update
        skew = 400 if self.number == SKEWED else 0
        return {"ok": True, "running": list(self.services), "config": dict(self.settings), "now": int(now) + skew, "version": self.version, "cert_not_after": None,
                "disk_free_mb": 2000 + self.number * 37, "uptime_s": int(now - self.boot), "pod_uptime_s": int(now - self.pod_boot), "last_update": shown,
                "deploy_history": self.ledger[-3:], "intent": dict(self.intent), "edge_translate": False, "action": "status"}

    def start_update(self, to: str, now: float) -> None:
        if self.update is None:
            self.update = {"to": to, "started": now}
            self.ledger.append({"ts": int(now), "action": "update", "ref": to, "prior_ref": self.version, "state": "pending", "operator": "gateway"})

    def command(self, action: str, args: dict, now: float) -> dict | None:
        if self.number == OFFLINE:
            return None
        if action in edge_commands.ACTIONS:
            try:
                edge_commands.validate(action, args)
            except ValueError as exc:
                return {"ok": False, "error": str(exc), "action": action}
        if action == "status":
            return self.status(now)
        if action == "restart":
            return {"ok": True, "service": args["service"], "output": "restarted (mock)", "action": action}
        if action == "restart_pod":
            self.pod_boot = now + 6
            return {"ok": True, "note": "restarting the container in about 5 seconds (mock)", "action": action}
        if action == "reboot":
            self.boot = self.pod_boot = now + 6
            return {"ok": True, "note": "rebooting the device in about 5 seconds (mock)", "action": action}
        if action == "update":
            self.start_update("rollback" if args.get("rollback") else args["to"], now)
            return {"ok": True, "started": True, "note": "update runs detached (mock)", "action": action}
        if action == "os_update":
            return {"ok": True, "started": True, "note": "OS patching runs detached (mock)", "action": action}
        if action == "config":
            self.settings.update({k: str(v) for k, v in args["set"].items()})
            return {"ok": True, "applied": args["set"], "restart": [], "action": action}
        if action == "logs":
            return {"ok": True, "service": args["service"], "log": f"[mock] {args['service']} running\n" * 3, "action": action}
        if action == "exec":
            return {"ok": True, "rc": 0, "stdout": "mock output\n", "stderr": "", "action": action}
        return {"ok": False, "error": f"unknown action: {action}", "action": action}

    def pull(self, intent: dict, views: dict, now: float) -> None:
        """What the real router does every few minutes: take the settings of a newer intent, and start the release or rollback it is offered."""
        from .fleet_intent import offered
        if self.number == OFFLINE:
            return
        if intent["version"] > self.intent["version"]:
            self.settings.update(intent["settings"])
            self.intent = {"version": intent["version"], "error": None}
        release, rollback = offered(self.name.rsplit("/", 1)[-1], intent, views)
        if rollback:
            self.start_update("rollback", now)
        elif release and release != self.version and not (self.last_update and self.last_update.get("to") == release and self.last_update.get("rc")):
            self.start_update(release, now)


_FLEET: dict[str, MockRouter] = {}


def fleet(now: float | None = None) -> dict[str, MockRouter]:
    now = time.time() if now is None else now
    if len(_FLEET) != count():
        _FLEET.clear()
        _FLEET.update({NAMES[n - 1]: MockRouter(n, now) for n in range(1, count() + 1)})
    return _FLEET


def names() -> list[str]:
    return list(fleet())


async def handle(target: str, action: str, args: dict) -> dict | None:
    router = fleet().get(target)
    return router.command(action, args, time.time()) if router else None


def tick(intent: dict, views: dict) -> None:
    now = time.time()
    for router in fleet().values():
        router.pull(intent, views, now)
