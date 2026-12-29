#!/usr/bin/env python3
"""ntfy_alerts.py — tell the operator through ntfy when something on the gateway needs attention.

Alerts: an edge router that has been gone for a while (its liveliness tokens vanished), a listed edge router not heard for days (the admin's
fleet-alerts.json, api/fleet_pending.py), the policy signer ending soon or ended, a disk filling up.
Each alert is sent when it starts, repeated now and then while it lasts, and a "resolved" message is sent when it clears.

Where it sends is decided only by the environment, never by the repository:
  NTFY_URL            required; the server, for example https://ntfy.example.org. Must be https (NTFY_ALLOW_HTTP=1 for a private network),
                      must carry no credentials, and may not be the public ntfy.sh unless NTFY_ALLOW_PUBLIC=1: a topic there is readable and
                      writable by anyone who guesses its name, so alerts about edge routers would leak and fake ones could be posted.
  NTFY_TOPIC          topic name (default EFDI); on a server with access control it is private
  NTFY_TOKEN          optional access token, sent as a Bearer header (keep it in the environment file, mode 600)
  NTFY_EDGE_GRACE_S   how long an edge may be silent before alerting (default 300)
  NTFY_SIGNER_DAYS    policy signer warning threshold (default 10)
  NTFY_DISK_PCT       disk usage warning threshold (default 85)
Messages contain names and numbers only, never keys, tokens or addresses.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import release_watch
from protocols.vendors.random import edge_roots

REMIND_S = 6 * 3600
CHECK_S = 60


MAX_EDGE_ALERTS = int(os.environ.get("NTFY_MAX_EDGE_ALERTS", "5") or "5")


def validate_url(url: str, *, allow_public: bool = False, allow_http: bool = False) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError("NTFY_URL must be an http(s) address with a host")
    if parts.username or parts.password:
        raise ValueError("NTFY_URL must not carry credentials; use NTFY_TOKEN")
    if parts.scheme == "http" and not allow_http:
        raise ValueError("NTFY_URL must be https (set NTFY_ALLOW_HTTP=1 only on a private network)")
    if (parts.hostname == "ntfy.sh" or parts.hostname.endswith(".ntfy.sh")) and not allow_public:
        raise ValueError("the public ntfy.sh is readable and writable by anyone who guesses the topic; run your own server (or set NTFY_ALLOW_PUBLIC=1)")
    return url.strip().rstrip("/")


def send(url: str, topic: str, token: str, title: str, body: str, priority: str = "default", tags: str = "") -> None:
    request = urllib.request.Request("{}/{}".format(url, topic), data=body.encode("utf-8"), method="POST")
    request.add_header("Title", title.encode("ascii", "replace").decode())
    request.add_header("Priority", priority)
    if tags:
        request.add_header("Tags", tags)
    if token:
        request.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=10) as response:
        response.read(256)


class Alerts:
    """Edge-triggered alerts: send on start, remind while it lasts, send 'resolved' on clear. `sender(title, body, priority, tags)` does the delivery."""

    def __init__(self, sender, remind_s: float = REMIND_S, clock=time.time):
        self._sender, self._remind_s, self._clock = sender, remind_s, clock
        self._active: dict[str, float] = {}
        self.failures, self.last_ok, self.last_error = 0, None, ""        # consecutive failed deliveries: a dead ntfy server must show somewhere other than ntfy

    def status(self) -> dict:
        return {"consecutive_failures": self.failures, "last_ok": self.last_ok, "last_error": self.last_error, "active": len(self._active), "at": self._clock()}

    def update(self, key: str, firing: bool, title: str, body: str, priority: str = "default", tags: str = "warning") -> None:
        now = self._clock()
        if firing:
            last = self._active.get(key)
            if last is None or now - last >= self._remind_s:
                if self._deliver(title, body, priority, tags):
                    self._active[key] = now
        elif key in self._active:
            if self._deliver("Resolved: " + title, body, "low", "white_check_mark"):
                del self._active[key]

    def once(self, title: str, body: str) -> bool:
        """News, not a fault: no reminder and no "resolved"."""
        return self._deliver(title, body, "default", "package")

    def _deliver(self, title, body, priority, tags) -> bool:
        try:
            self._sender(title, body, priority, tags)
            self.failures, self.last_ok, self.last_error = 0, self._clock(), ""
            return True
        except (OSError, urllib.error.URLError) as exc:
            self.failures += 1
            self.last_error = type(exc).__name__
            print("ntfy: could not send ({}); will try again".format(type(exc).__name__), flush=True)
            return False


class EdgePresence:
    """Which namespaces have live presence tokens, and since when one has had none."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._alive: dict[str, set[str]] = {}
        self._gone_since: dict[str, float] = {}

    def token(self, key: str, alive: bool) -> None:
        namespace, _, service = key.partition("/_meta/alive/")
        if not service:
            return
        services = self._alive.setdefault(namespace, set())
        if alive:
            services.add(service)
            self._gone_since.pop(namespace, None)
        else:
            services.discard(service)
            if not services:
                self._gone_since.setdefault(namespace, self._clock())

    def silent(self, grace_s: float, own: str = "") -> dict[str, float]:
        """Namespaces (other than the gateway's own) with no live token for longer than the grace time -> seconds silent."""
        now = self._clock()
        return {ns: now - since for ns, since in self._gone_since.items() if ns != own and now - since >= grace_s}


def signer_days_left(path: str) -> float | None:
    try:
        from cryptography import x509
        certificate = x509.load_pem_x509_certificate(open(path, "rb").read())
    except (OSError, ValueError, ImportError):
        return None
    return (certificate.not_valid_after_utc - datetime.now(timezone.utc)).total_seconds() / 86400


def stale_edges(path: str) -> tuple[list[str], int]:
    """(stale listed edge routers, days) from the admin's fleet-alerts.json; nothing when the file is missing or unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return [str(n) for n in data.get("stale_edges") or []][:50], int(data.get("days") or 0)
    except (OSError, ValueError, AttributeError, TypeError):
        return [], 0


def reconcile_findings(path: str, key: str = "reconcile") -> list[str]:
    """The admin's reconcile findings (fleet-alerts.json `reconcile`, or `problems`; api/fleet_pending.py); nothing when the file is missing or unreadable."""
    try:
        with open(path, encoding="utf-8") as handle:
            return [str(n)[:200] for n in json.load(handle).get(key) or []][:50]
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def run_checks(alerts: Alerts, presence: EdgePresence, *, own: str, grace_s: float, signer_path: str, signer_days: float, disk_pct: float,
               disk_paths: tuple[str, ...], fleet_path: str = "") -> None:
    listed = edge_roots.listed()
    silent = {namespace: seconds for namespace, seconds in presence.silent(grace_s, own).items()
              if listed is None or namespace in listed or not namespace.endswith("-edge")}      # an edge nobody approved, or a removed one, is not missed
    # A power cut or a link failure silences many edges at once: the first MAX_EDGE_ALERTS get their own notification, the rest one summary,
    # so a phone is not buried in a hundred messages (an alert already sent keeps its own resolve message).
    tracked = {k[5:] for k in alerts._active if k.startswith("edge:")}
    singles = set(tracked & set(silent))
    for namespace in sorted(silent, key=lambda n: -silent[n]):
        if len(singles) >= MAX_EDGE_ALERTS:
            break
        singles.add(namespace)
    for namespace in singles | tracked:
        minutes = int(silent.get(namespace, 0) // 60)
        alerts.update("edge:" + namespace, namespace in silent, "Edge router silent: " + namespace,
                      "No sign of life from {} for {} min.".format(namespace, minutes), "high", "rotating_light")
    more = sorted(set(silent) - singles)
    alerts.update("edges:more", bool(more), "{} more edge routers silent".format(len(more)),
                  "No sign of life for {} min or more from: {}{}.".format(int(min(silent[n] for n in more) // 60) if more else 0, ", ".join(more[:10]),
                                                                        " and others" if len(more) > 10 else ""), "high", "rotating_light")
    stale, stale_for = stale_edges(fleet_path) if fleet_path else ([], 0)
    alerts.update("edges:stale", bool(stale), "{} listed edge routers not heard for {} days".format(len(stale), stale_for),
                  "Still on the Edge routers list but not heard for {}+ days: {}. Remove them on the Edge routers page if they are gone.".format(
                      stale_for, ", ".join(stale[:10]) + (" and others" if len(stale) > 10 else "")), "default", "hourglass")
    found = reconcile_findings(fleet_path) if fleet_path else []
    alerts.update("reconcile", bool(found), "{} fleet records do not match".format(len(found)),
                  "; ".join(found[:5]) + (" and {} more".format(len(found) - 5) if len(found) > 5 else "") + ". Report only: nothing was changed.",
                  "default", "mag")
    problems = reconcile_findings(fleet_path, "problems") if fleet_path else []
    alerts.update("problems", bool(problems), "The gateway needs attention", "; ".join(problems) + ".", "high", "warning")
    days = signer_days_left(signer_path) if signer_path else None
    if days is not None:
        alerts.update("signer", days < signer_days, "Policy signer ends soon" if days > 0 else "Policy signer has expired",
                      "The policy signer {} ({:.1f} days). Renew it with scripts/pki/init-policy-signer.sh.".format("ends in" if days > 0 else "ended", days),
                      "high" if days <= 3 else "default", "key")
    for path in disk_paths:
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        pct = 100 * usage.used / usage.total
        alerts.update("disk:" + path, pct >= disk_pct, "Disk filling up: " + path, "{} is {:.0f}% full.".format(path, pct), "high" if pct >= 95 else "default", "floppy_disk")


# Where a release is installed. A T2 (and any other repository) is not updated from this console.
_INSTALL_AT = {"EFDI-Gateway": "Install it on the Gateways page.", "EFDI-Edge": "Give it to the routers on the Edge routers page, Rollout."}


def tell_releases(alerts: Alerts, state_dir: str) -> None:
    """One message for each release that release_watch.py found and that does not run here yet; what was told is kept over a restart."""
    memory = Path(state_dir, "ntfy-releases.json")
    try:
        told = json.loads(memory.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        told = {}
    for row in release_watch.news(Path(state_dir))["repositories"]:
        name, newest = row["name"], row["newest"]
        if not newest or told.get(name) == newest or release_watch.version(newest) <= release_watch.version(row["installed"]):
            continue
        if alerts.once("New release: {} {}".format(name, newest), _INSTALL_AT.get(name, "Install it on its own machine.") + " The signature is checked then."):
            told[name] = newest
            memory.write_text(json.dumps(told), encoding="utf-8")


def write_status(state_dir: str, alerts: Alerts) -> None:
    """`${POD_STATE_DIR}/ntfy-status.json`: read by scripts/health.sh, so a notifier that cannot deliver is reported by something that is not the notifier."""
    if not state_dir:
        return
    try:
        path = os.path.join(state_dir, "ntfy-status.json")
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(alerts.status(), handle)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def own_namespace() -> str:
    """Where presence.py announces this gateway's own services."""
    from namespace_prefix import topic_root
    return topic_root()


def main() -> None:
    env = os.environ.get
    try:
        url = validate_url(env("NTFY_URL", ""), allow_public=env("NTFY_ALLOW_PUBLIC") == "1", allow_http=env("NTFY_ALLOW_HTTP") == "1")
    except ValueError as exc:
        print("ntfy-alerts: not starting: {}".format(exc), flush=True)
        return
    topic, token = env("NTFY_TOPIC", "EFDI"), env("NTFY_TOKEN", "")
    alerts = Alerts(lambda title, body, priority, tags: send(url, topic, token, title, body, priority, tags))
    presence = EdgePresence()
    own = own_namespace()
    from protocols.vendors.random.gateway import open_session
    while True:
        try:
            session = open_session()
            break
        except Exception as exc:  # noqa: BLE001
            print("ntfy-alerts Zenoh connect failed: {} — retry in 10s".format(type(exc).__name__), flush=True)
            time.sleep(10)
    import zenoh
    session.liveliness().declare_subscriber("**/_meta/alive/**", lambda sample: presence.token(str(sample.key_expr), sample.kind == zenoh.SampleKind.PUT), history=True)
    state_dir = env("POD_STATE_DIR", "")
    paths = tuple(p for p in ("/", state_dir) if p)
    print("ntfy-alerts: sending to {} topic {}".format(url, topic), flush=True)
    while True:
        run_checks(alerts, presence, own=own, grace_s=float(env("NTFY_EDGE_GRACE_S", "300")),
                   signer_path=env("EFDI_POLICY_SIGNER_CERT_PATH", os.path.join(state_dir, "pki", "policy-signer-cert.pem") if state_dir else ""),
                   signer_days=float(env("NTFY_SIGNER_DAYS", "10")), disk_pct=float(env("NTFY_DISK_PCT", "85")), disk_paths=paths,
                   fleet_path=os.path.join(state_dir, "zenoh", "fleet-alerts.json") if state_dir else "")
        if state_dir:
            tell_releases(alerts, state_dir)
        write_status(state_dir, alerts)
        time.sleep(CHECK_S)


if __name__ == "__main__":
    main()
