#!/usr/bin/env python3
"""Local control plane for the Zenoh Admin UI.

The bridges and output layers intentionally run as ordinary host processes,
not as one Docker container per integration.  This small localhost service is
the safe seam between the web API and that PID-managed runtime.  It accepts
only a fixed service allow-list, updates the deployment .env as data (never
as shell), and delegates lifecycle work to the existing start.sh/stop.sh
entrypoints.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import pty
import re
import secrets
import signal
import socketserver
import ssl
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request as urllib_request
from urllib.parse import quote, unquote, urlparse

import backup_run
import host_tasks
import release_follow
import vuln_scan
import link_stats

# repo-root/compose/control/admin_control.py — three levels down from repo
# root. This used to be repo-root/compose/admin_control.py (two levels down,
# parents[1]) before the file moved into a control/ subdirectory in 8535efa;
# every ROOT-relative path below (ENV_FILE, START_SCRIPT, docker-compose.yml)
# still assumes repo root, so parents[1] silently resolved one directory too
# shallow ever since — ENV_FILE became compose/compose/.env, a phantom file
# WebUI saves were writing to (and reading back from, so it looked like it
# worked) while the real compose/.env docker-compose and native processes
# actually read never changed.
ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = Path(os.environ.get("POD_STATE_DIR", str(ROOT / "compose" / "state")))
ENV_FILE = Path(os.environ.get("EFDI_ENV_FILE", str(ROOT / "compose" / ".env")))
START_SCRIPT = ROOT / "scripts" / "start.sh"
STOP_SCRIPT = ROOT / "scripts" / "stop.sh"
NETBIRD_INSTANCE_SCRIPT = ROOT / "scripts" / "netbird-instance.sh"
CONTROL_HOST = os.environ.get("EFDI_CONTROL_BIND", "127.0.0.1")
CONTROL_PORT = int(os.environ.get("EFDI_CONTROL_PORT", "18896"))


def _effective_control_token() -> str:
    explicit = os.environ.get("EFDI_CONTROL_TOKEN", "")
    if explicit:
        return explicit
    secret = os.environ.get("ZENOH_ADMIN_SECRET_KEY", "")
    if not secret:
        return ""
    return hashlib.sha256(f"efdi-control-v1:{secret}".encode()).hexdigest()


CONTROL_TOKEN = _effective_control_token()
SHELL_HOST = os.environ.get("EFDI_SHELL_CONTROL_HOST", "127.0.0.1")
SHELL_PORT = int(os.environ.get("EFDI_SHELL_CONTROL_PORT", "18897"))
SHELL_CONTAINER = os.environ.get("ZENOH_ROUTER_CONTAINER", "efdi-pod-zenoh-router")
SHELL_MAX_SECONDS = 5 * 60
LOG_TAIL_BYTES = 256 * 1024
CONFIG_VALIDATE_MAX_BYTES = 256 * 1024
SITAWARE_HQ_NVG_HEALTH_MAX_BYTES = 64 * 1024
SITAWARE_HQ_NVG_PULL_STALE_SECONDS = 60.0
_ROUTER_CA_CERT_VALUE = os.environ.get("EFDI_ROUTER_CA_CERT_PATH", "")
_ROUTER_CA_KEY_VALUE = os.environ.get("EFDI_ROUTER_CA_KEY_PATH", "")
_ROUTER_CA_CHAIN_VALUE = os.environ.get("EFDI_ROUTER_CA_CHAIN_PATH", "")
_STEP_CA_STATE_VALUE = os.environ.get("EFDI_STEP_CA_STATE_PATH", "")
_STEP_CA_IMAGE = os.environ.get(
    "EFDI_STEP_CA_IMAGE",
    "smallstep/step-ca:0.30.2@sha256:a2b17872915c193259b75a5474c398326f41bd199f0842093e52cf4182bc8270",
)
ROUTER_CA_CERT_PATH = Path(_ROUTER_CA_CERT_VALUE) if _ROUTER_CA_CERT_VALUE else None
ROUTER_CA_KEY_PATH = Path(_ROUTER_CA_KEY_VALUE) if _ROUTER_CA_KEY_VALUE else None
ROUTER_CA_CHAIN_PATH = Path(_ROUTER_CA_CHAIN_VALUE) if _ROUTER_CA_CHAIN_VALUE else None
STEP_CA_STATE_PATH = Path(_STEP_CA_STATE_VALUE) if _STEP_CA_STATE_VALUE else None
PID_DIR = STATE_DIR / ".pids"
_CONFINE = ROOT / "scripts" / "confine.sh"      # starts a service without Docker, sudo and the admin secrets
LOG_DIR = STATE_DIR / "logs"
LAUNCHER_STATE_FILE = STATE_DIR / "launcher-state.env"
_ENV_LOCK = threading.Lock()

# Several SitaWare HQ instances can poll the NVG feed, added and removed live from the admin UI
# (zenoh-admin/api/sitaware_targets.py). Not routed through _action/start.sh, which assume one fixed process per
# catalog name: this agent reads the two files the API writes and reconciles the processes itself.
_SITAWARE_VENV_PYTHON = ROOT / "compose" / "venv" / "bin" / "python3"

# One or more SitaWare HQ instances polling EFDI's own
# NVG feed (bridges/vendors/sitaware/sitaware_bridge.py --direction out), instead of the single SITAWARE_HQ_NVG_*
# .env slot.
SITAWARE_EGRESS_MANIFEST_PATH = Path(os.environ.get(
    "EFDI_SITAWARE_EGRESS_MANIFEST_PATH", str(STATE_DIR / "zenoh" / "sitaware-egress-targets.json")))
SITAWARE_EGRESS_SECRET_PATH = Path(os.environ.get(
    "EFDI_SITAWARE_EGRESS_SECRET_PATH", str(STATE_DIR / "zenoh" / "sitaware-egress-secrets.json")))
_SITAWARE_LAYER_SCRIPT = ROOT / "compose" / "bridges" / "vendors" / "sitaware" / "sitaware_bridge.py"


# The service catalogue is compose/services.list, the same file the launcher and stop.sh read; the commands stay in start.sh.
SERVICES_FILE = ROOT / "compose" / "services.list"
_GROUPS = {"Infrastructure", "Open-data bridges", "Sensor bridges", "Raw ingress", "Protocols", "C2 outputs", "C2 inputs"}


def _read_services(path: Path) -> list[list[str]]:
    """[name, group, script, direction, flags, description] per line. A bad line is an error, never skipped (rules as in scripts/_services.sh)."""
    rows: list[list[str]] = []
    names: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        if not line or line.startswith("#"):
            continue
        row = line.split("|")
        if (len(row) != 6 or not re.fullmatch(r"[A-Za-z0-9_-]+", row[0]) or row[0] in names or row[1] not in _GROUPS
                or not row[2] or row[3] not in ("", "in", "out") or row[4] not in ("", "stop-bridges")
                or not row[5]):
            raise ValueError(f"{path} line {number}: bad service line: {line}")
        names.add(row[0])
        rows.append(row)
    return rows


_SERVICES = _read_services(SERVICES_FILE)
SERVICE_SPECS = [(name, group, description) for name, group, _, _, _, description in _SERVICES]
SERVICE_NAMES = {name for name, _, _ in SERVICE_SPECS}

# Which file backs each service, shown in the UI. "(...)" = a container or a timer. Most decoders run ../transformer/main.py.
SERVICE_SOURCES = {name: script for name, _, script, *_ in _SERVICES}


# A service's role is the direction its data flows, told by its group in SERVICE_SPECS, never by its folder: most decoders run the one
# program ../transformer/main.py. bridge = into the fabric, protocol = one format in the fabric to another, layer = out to a C2 system.
_KIND_OF_GROUP = {"Infrastructure": "infrastructure", "Protocols": "protocol", "C2 outputs": "layer"}
_KINDS = {name: _KIND_OF_GROUP.get(group, "bridge") for name, group, _ in SERVICE_SPECS}


# Services that share one script and differ only by `--direction` (the TAK bridge runs both ways).
SERVICE_DIRECTION = {name: direction for name, _, _, direction, *_ in _SERVICES if direction}


def _service_kind(name: str, source: str) -> str:
    """For supervisor.py, which is shared with a repository whose agent works out the role from both arguments."""
    return _KINDS[name]


_SERVICE_REQUIRED_KEYS = {
    "nffi_layer": ("NFFI_LAYER_CONNECT",),
    "ffi_layer": ("FFI_LAYER_CONNECT",),
    "nffi-bridge": ("NFFI_HOST", "NFFI_PORT"),
    "ffi-bridge": ("FFI_HOST", "FFI_PORT"),
}


# Operational values are editable from the UI.  Secret values are accepted
# and written but are never returned by GET.  Prefix matching is intentionally
# narrow: arbitrary environment variables would become an injection surface.
EDITABLE_EXACT = {
    "PARTNER_NAMESPACE", "NAMESPACE_PREFIX", "NAMESPACE_PREFIX_FILE",
    "DATA_NAMESPACE_PREFIX",
    "EFDI_STEP_CA_URL", "EFDI_STEP_RENEW_CERT_PATH", "EFDI_STEP_RENEW_KEY_PATH",
    "EFDI_STEP_RENEW_ROOT_PATH", "EFDI_STEP_RENEW_RUNTIME_CERT_PATH",
    "EFDI_STEP_RENEW_CHECK_SECONDS", "EFDI_STEP_RENEW_BEFORE_SECONDS",
    "EFDI_ROUTER_CA_CERT_PATH", "EFDI_ROUTER_CA_KEY_PATH", "EFDI_ROUTER_CA_CHAIN_PATH",
    "EFDI_POLICY_SIGNER_CERT_PATH", "EFDI_POLICY_SIGNER_KEY_PATH", "EFDI_STEP_CA_STATE_PATH",
    "ZENOH_LOCAL_ENDPOINT", "ZENOH_LISTEN_PORT", "ZENOH_LOCAL_TCP_PORT",
    "ZENOH_VERIFY_NAME_ON_CONNECT", "ZENOH_PLUGINS_LOADING_ENABLED", "ZENOH_MQTT_ENABLED", "ZENOH_MQTT_BIND",
    "RELAY_KEYS", "RELAY_SKIP", "RELAY_ALIASES", "RELAY_MAX_PEERS",
    "ASTERIX_PORT", "ASTERIX_BIND", "ASTERIX_CATEGORIES", "ASTERIX_MULTICAST_GROUP",
    "ASTERIX_MULTICAST_INTERFACE", "ASTERIX_ALLOW_SOURCE",
    "ASTERIX_ZENOH_UPSTREAM_ENDPOINT", "ASTERIX_ZENOH_UPSTREAM_ROOT",
    "EDGE_RAW_ROOTS", "EDGE_RAW_RATE_PER_S", "RELEASE_SOURCES",
    "TAK_HOST", "TAK_HOST_FALLBACK", "TAK_HOST_TAILSCALE", "TAK_PORT", "TAK_TLS", "TAK_TLS_SERVER_NAME",
    "TAK_CERT", "TAK_KEY", "TAK_CA",
    "TAK_INGEST_PORT", "TAK_INGEST_TLS", "TAK_INGEST_CERT", "TAK_INGEST_KEY", "TAK_INGEST_CA",
    "SITAWARE_URL",
    "SITAWARE_HQ_NVG_ENABLE", "SITAWARE_HQ_NVG_BIND", "SITAWARE_HQ_NVG_PORT", "SITAWARE_HQ_NVG_PATH",
    "SITAWARE_HQ_NVG_USER", "SITAWARE_HQ_NVG_PASS", "SITAWARE_HQ_NVG_TLS_CERT", "SITAWARE_HQ_NVG_TLS_KEY",
    "SITAWARE_HQ_NVG_STALE_S", "SITAWARE_HQ_NVG_MAX_TRACKS",
    "SITAWARE_HQ_NVG_ALLOW_ANONYMOUS", "SITAWARE_HQ_NVG_ALLOW_INSECURE_HTTP",
    "EFDI_LOCAL_FABRIC_LABEL", "EFDI_LOCAL_FABRIC_ENDPOINTS", "EFDI_LOCAL_FABRIC_PROFILE",
    "ZENOH_LOG", "EFDI_OVERLAY",
    "MQTT_HOST", "MQTT_PORT", "MQTT_TOPIC", "MQTT_USER", "MQTT_PASS", "MQTT_TLS",
    "MQTT_QOS", "MQTT_CLIENT_ID", "MQTT_INPUT_TOPIC",
    "SPARKPLUG_INPUT_TOPIC", "SPARKPLUG_MAX_NODES",
    "STANAG4609_SRT_URL", "STANAG4609_SOURCE",
    "STANAG4609_VIDEO_RELAY_ENABLE", "STANAG4609_VIDEO_PATH",
    "CAP_INPUT_TOPIC", "CAP_ACTIVE_ONLY",
    "SENSOR_HEALTH_INPUT_TOPIC", "MISSION_ROUTE_INPUT_TOPIC",
    "SAPIENT_HOST", "SAPIENT_PORT", "SAPIENT_LISTEN_PORT", "SAPIENT_BIND", "SAPIENT_ALLOW_PEER",
    "SAPIENT_ZENOH_RAW", "SAPIENT_RAW_PORT", "SAPIENT_RAW_TOPIC",
    "COT_UDP_PORT", "COT_TCP_PORT", "COT_BIND", "COT_ALLOW", "COT_TIMEOUT_S",
    "STANAG5516_PORT", "STANAG5516_BIND", "STANAG5516_ALLOW",
    "STANAG4586_HOST", "STANAG4586_PORT", "STANAG4586_PROFILE", "STANAG4586_ZENOH_RAW", "STANAG4586_RAW_PORT", "STANAG4586_RAW_TOPIC",
    "STANAG4586_RAW_PORT",
}
EDITABLE_PREFIXES = ("NFFI_", "FFI_")
CAT_KEY_RE = re.compile(r"^CAT[0-9]{1,3}_")                                    # every ASTERIX category's port, bind, allow list and radar metadata
SECRET_MARKERS = ("PASS", "PASSWORD", "PASSPHRASE", "TOKEN", "SECRET", "KEY")      # whole words of the name: CAT34_RADAR_PASSIVE and RELAY_KEYS are not secrets
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def _is_secret(key: str) -> bool:
    return any(word in SECRET_MARKERS for word in key.split("_"))


def _allowed_key(key: str) -> bool:
    return key in EDITABLE_EXACT or key.startswith(EDITABLE_PREFIXES) or bool(CAT_KEY_RE.match(key))


def _read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        with ENV_FILE.open(encoding="utf-8") as handle:
            for raw in handle:
                line = raw.rstrip("\r\n")
                if not line or line.lstrip().startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                if KEY_RE.fullmatch(key):
                    values[key] = value
    except OSError:
        pass
    return values


def _write_env(updates: dict[str, str]) -> None:
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _ENV_LOCK:
        try:
            original = ENV_FILE.read_text(encoding="utf-8").splitlines()
        except OSError:
            original = []
        seen: set[str] = set()
        output: list[str] = []
        for line in original:
            if "=" not in line or line.lstrip().startswith("#"):
                output.append(line)
                continue
            key = line.split("=", 1)[0]
            if key in updates:
                output.append(f"{key}={updates[key]}")
                seen.add(key)
            else:
                output.append(line)
        for key, value in updates.items():
            if key not in seen:
                output.append(f"{key}={value}")
        fd, temporary = tempfile.mkstemp(prefix=".efdi-env.", dir=str(ENV_FILE.parent), text=True)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("\n".join(output).rstrip("\n") + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, ENV_FILE)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    if updates.get("NAMESPACE_PREFIX"):
        _write_shared(STATE_DIR / "namespace-prefix", updates["NAMESPACE_PREFIX"] + "\n")
    if "DATA_NAMESPACE_PREFIX" in updates:
        _write_shared(STATE_DIR / "data-topic-prefix", updates["DATA_NAMESPACE_PREFIX"] + "\n")


def _write_shared(path: Path, text: str) -> None:
    """Into the same file: the console mounts this one file and may write it through its group; a new file in its place has neither."""
    try:
        path.write_text(text, encoding="utf-8")
    except PermissionError:      # right after a first install this process is not yet in the group (service-perms.sh); the folder is its own
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)


def _pid_record(name: str) -> tuple[int | None, bool]:
    try:
        value = (PID_DIR / f"{name}.pid").read_text().strip()
        pid = int(value)
    except (OSError, ValueError):
        return None, False
    if pid <= 0:
        return None, True
    return pid, True


def _nonnegative_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _nonnegative_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


def _classify_sitaware_hq_nvg_health(health: object) -> tuple[str, dict]:
    """Reduce the local feed health response to non-sensitive runtime details."""
    if not isinstance(health, dict) or health.get("status") != "ok":
        return "health-unavailable", {}
    feed_requests = health.get("feed_requests")
    if not isinstance(feed_requests, dict):
        return "health-unavailable", {}

    tracks = _nonnegative_int(health.get("tracks"))
    successful = _nonnegative_int(feed_requests.get("successful_requests"))
    unauthorized = _nonnegative_int(feed_requests.get("unauthorized_requests"))
    age = _nonnegative_number(feed_requests.get("seconds_since_last_success"))
    last_success = feed_requests.get("last_successful_request")
    last_unauthorized = feed_requests.get("last_unauthorized_request")
    if tracks is None or successful is None or unauthorized is None:
        return "health-unavailable", {}
    if last_success is not None and not isinstance(last_success, str):
        return "health-unavailable", {}
    if last_unauthorized is not None and not isinstance(last_unauthorized, str):
        return "health-unavailable", {}

    details = {
        "tracks": tracks,
        "successful_requests": successful,
        "unauthorized_requests": unauthorized,
        "last_successful_request": last_success,
        "last_unauthorized_request": last_unauthorized,
        "seconds_since_last_success": age,
    }
    unauthorized_is_latest = (
        last_unauthorized is not None
        and (last_success is None or last_unauthorized > last_success)
    )
    if unauthorized_is_latest:
        return "auth-failed", details
    if successful == 0:
        return "waiting-for-client", details
    if age is None:
        return "health-unavailable", {}
    if age > SITAWARE_HQ_NVG_PULL_STALE_SECONDS:
        return "client-stale", details
    return "client-connected", details


def _probe_sitaware_hq_nvg(values: dict[str, str]) -> object | None:
    """Read the authenticated feed health endpoint over host loopback only."""
    try:
        port = int(values.get("SITAWARE_HQ_NVG_PORT", "8088"))
    except ValueError:
        return None
    if not 1 <= port <= 65535:
        return None

    use_tls = bool(
        values.get("SITAWARE_HQ_NVG_TLS_CERT")
        and values.get("SITAWARE_HQ_NVG_TLS_KEY")
    )
    scheme = "https" if use_tls else "http"
    headers = {"Accept": "application/json"}
    username = values.get("SITAWARE_HQ_NVG_USER", "")
    password = values.get("SITAWARE_HQ_NVG_PASS", "")
    if username or password:
        token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    request = urllib_request.Request(
        f"{scheme}://127.0.0.1:{port}/healthz",
        headers=headers,
    )
    kwargs: dict[str, object] = {"timeout": 1.0}
    if use_tls:
        # This probe never leaves host loopback; deployment certificates usually
        # identify the externally reachable feed address rather than 127.0.0.1.
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        kwargs["context"] = context
    try:
        with urllib_request.urlopen(request, **kwargs) as response:
            body = response.read(SITAWARE_HQ_NVG_HEALTH_MAX_BYTES + 1)
            if response.status != 200 or len(body) > SITAWARE_HQ_NVG_HEALTH_MAX_BYTES:
                return None
    except (OSError, ValueError):
        return None
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _pid_is_service(pid: int, name: str) -> bool:
    """True only when /proc/{pid} is really THIS service's process.

    A pidfile records a PID, not an identity. When a service crashes, the OS is
    free to hand that same PID to an unrelated process; a bare /proc/{pid}
    existence check would then report the dead service as running (PID reuse).
    start.sh guards against this by matching the process cmdline against the
    service's script — the status endpoint must do the same or the UI drifts
    from the runtime. File-backed services are validated here; non-file
    services (the Docker router, the agent itself) are handled elsewhere.
    """
    source = SERVICE_SOURCES.get(name, "")
    if not source.endswith(".py"):
        return True
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    cmdline = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
    return source in cmdline


_PREREQ_TTL_S = 10.0
_prereq_cache: dict = {"at": 0.0, "data": {}}


def _prereqs() -> dict:
    """{service: (ready, hint)} as reported by start.sh's own guards.

    start.sh already knows which services cannot run — svc_ready/svc_hint skip
    them with a reason instead of launching something that would exit at once.
    The UI did not, so it offered Start on an unconfigured service, the process
    died immediately, and the result showed up as CRASHED with nothing to act
    on. Asking start.sh keeps one copy of those rules; re-deriving them here
    would give two that drift.

    Cached briefly: the status endpoint is polled, and this is a subprocess.
    Failures are non-fatal — an unavailable report just means no service is
    reported blocked, which is the pre-existing behaviour.
    """
    now = time.monotonic()
    if now - _prereq_cache["at"] < _PREREQ_TTL_S:
        return _prereq_cache["data"]
    data: dict = {}
    try:
        env = os.environ.copy()
        env["EFDI_NONINTERACTIVE"] = "1"
        result = subprocess.run(
            [str(START_SCRIPT), "--check-all"], cwd=str(ROOT), env=env,
            capture_output=True, text=True, timeout=30, check=False,
        )
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                parts = line.split("\t")
                if len(parts) >= 2:
                    data[parts[0]] = (parts[1] == "ready",
                                      parts[2].strip() if len(parts) > 2 else "")
    except (OSError, subprocess.SubprocessError):
        data = {}
    _prereq_cache["at"] = now
    _prereq_cache["data"] = data
    return data


def _blocked_reason(name: str) -> str:
    """Why this service cannot start, or "" if nothing is blocking it."""
    ready, hint = _prereqs().get(name, (True, ""))
    if ready:
        return ""
    # svc_hint's text is only meaningful for a service that is NOT ready; the
    # ready-state hints describe the configured endpoint instead.
    return hint or "required configuration is missing"


# The ASTERIX service is a BUNDLE: start.sh runs cat.py once per --category as
# separate child processes (asterix-bridge + asterix-cat<NN>[-raw]), each with its
# own pidfile. There is no single 'asterix.pid', so status must aggregate the
# children — otherwise the bundle always reads 'stopped' in the WebUI even while
# every category is live.
_BUNDLE_CHILD_PIDFILES = {
    "asterix": lambda: sorted(PID_DIR.glob("asterix-cat*.pid")) + [
        PID_DIR / "asterix-bridge.pid",
    ],
}


def _bundle_status(name: str) -> dict:
    present = [pf for pf in _BUNDLE_CHILD_PIDFILES[name]() if pf.exists()]
    reason = _blocked_reason(name)
    up, down = 0, []
    for pf in present:
        try:
            pid = int(pf.read_text().strip())
        except (OSError, ValueError):
            down.append(pf.stem)
            continue
        if pid > 0 and Path(f"/proc/{pid}").exists():
            up += 1
        else:
            down.append(pf.stem)
    if reason and not up:           # as in _service_status: no fault, and a receiver that runs is the more useful fact
        return {"name": name, "running": False, "status": "needs-config", "pid": None, "details": {"reason": reason}}
    if not present:
        return {"name": name, "running": False, "status": "stopped", "pid": None}
    if up and not down:
        return {"name": name, "running": True, "status": "running", "pid": None,
                "details": {"children_up": up}}
    if up and down:
        return {"name": name, "running": True, "status": "degraded", "pid": None,
                "details": {"children_up": up, "down": down}}
    return {"name": name, "running": False, "status": "crashed", "pid": None,
            "details": {"down": down}}


def _service_status(name: str) -> dict:
    if name in _BUNDLE_CHILD_PIDFILES:
        return _bundle_status(name)
    pid, pid_file_present = _pid_record(name)
    values = _read_env()
    required = _SERVICE_REQUIRED_KEYS.get(name, ())
    if required and not all(values.get(key, "") for key in required):
        return {"name": name, "running": False, "status": "needs-config", "pid": None}
    # A blocked service that is somehow still running is reported as running:
    # the live process is the more useful fact, and stopping it stays possible.
    reason = _blocked_reason(name)
    if reason and not (pid is not None and Path(f"/proc/{pid}").exists()):
        return {"name": name, "running": False, "status": "needs-config",
                "pid": None, "details": {"reason": reason}}
    if name == "zenoh":
        try:
            result = subprocess.run(
                ["docker", "compose", "-f", str(ROOT / "compose" / "docker-compose.yml"),
                 "ps", "zenoh-router", "--format", "{{.Status}}"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            status = result.stdout.strip() or "stopped"
            running = "up" in status.lower() or "healthy" in status.lower()
            return {"name": name, "running": running, "status": status, "pid": None}
        except (OSError, subprocess.TimeoutExpired):
            return {"name": name, "running": False, "status": "unavailable", "pid": None}
    pid_alive = pid is not None and Path(f"/proc/{pid}").exists() and _pid_is_service(pid, name)
    if pid_alive:
        if name == "sitaware-hq-nvg":
            status, details = _classify_sitaware_hq_nvg_health(
                _probe_sitaware_hq_nvg(values)
            )
            return {
                "name": name,
                "running": True,
                "status": status,
                "pid": pid,
                "details": details,
            }
        return {"name": name, "running": True, "status": "running", "pid": pid}
    if pid_file_present:
        return {"name": name, "running": False, "status": "crashed", "pid": pid}
    return {"name": name, "running": False, "status": "stopped", "pid": None}


def _prometheus_metrics() -> str:
    """Prometheus text-format snapshot of host-managed service state.

    Reuses _service_status so the scrape sees exactly what Runtime Control does.
    Served behind the same bearer token as the rest of the control API — a
    scraper configures `authorization: Bearer <EFDI_CONTROL_TOKEN>`.
    """
    lines = [
        "# HELP efdi_up Control agent liveness.",
        "# TYPE efdi_up gauge",
        "efdi_up 1",
        "# HELP efdi_service_up Service running state (1=running, 0=not).",
        "# TYPE efdi_service_up gauge",
    ]
    statuses = [(name, _service_status(name)) for name, _, _ in SERVICE_SPECS]
    for name, status in statuses:
        kind = _KINDS[name]
        up = 1 if status.get("running") else 0
        lines.append(f'efdi_service_up{{service="{name}",kind="{kind}"}} {up}')
    lines.append("# HELP efdi_service_tracks Live tracks reported by the service.")
    lines.append("# TYPE efdi_service_tracks gauge")
    for name, status in statuses:
        tracks = (status.get("details") or {}).get("tracks")
        if isinstance(tracks, (int, float)) and not isinstance(tracks, bool):
            lines.append(f'efdi_service_tracks{{service="{name}"}} {tracks}')
    return "\n".join(lines) + "\n"


def _selected() -> list[str]:
    try:
        lines = LAUNCHER_STATE_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    raw = ""
    for line in lines:
        if line.startswith("SELECTED_SERVICES="):
            raw = line.split("=", 1)[1]
            break
    return [item for item in raw.split(",") if item in SERVICE_NAMES]


def _write_selected(selected: list[str]) -> None:
    try:
        lines = LAUNCHER_STATE_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    saved = next((line.split("=", 1)[1].split(",") for line in lines if line.startswith("SELECTED_SERVICES=")), [])
    # The console cannot take infrastructure off the selection, and a name it does not know is not its to drop: both stay.
    selected = [name for name in selected if name in SERVICE_NAMES]
    selected += [name for name in saved if name and name not in selected and _KINDS.get(name, "infrastructure") == "infrastructure"]
    seen = False
    output: list[str] = []
    for line in lines:
        if line.startswith("SELECTED_SERVICES="):
            output.append("SELECTED_SERVICES=" + ",".join(selected))
            seen = True
        else:
            output.append(line)
    if not seen:
        output.append("SELECTED_SERVICES=" + ",".join(selected))
    LAUNCHER_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = LAUNCHER_STATE_FILE.with_name(f".{LAUNCHER_STATE_FILE.name}.tmp")
    temporary.write_text("\n".join(output).rstrip("\n") + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, LAUNCHER_STATE_FILE)


def _run_script(script: Path, args: list[str]) -> dict:
    env = os.environ.copy()
    env["EFDI_NONINTERACTIVE"] = "1"
    try:
        result = subprocess.run(
            [str(script), *args], cwd=str(ROOT), env=env, input="\n",
            capture_output=True, text=True, timeout=45, check=False,
        )
        output = (result.stdout + result.stderr).strip()
        return {"ok": result.returncode == 0, "returncode": result.returncode, "output": output[-8000:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": 124, "output": "control command timed out"}
    except OSError as exc:
        return {"ok": False, "returncode": 127, "output": str(exc)}


# Only zenoh-admin itself may be recreated this way — it's the one container
# whose env/bind-mounts are baked at create time and change when the WebUI
# writes a new PARTNER_NAMESPACE/NAMESPACE_PREFIX via the cert bootstrap flow
# (see zenoh-admin/api/certs_bootstrap.py). Not a general container-lifecycle
# endpoint: the docker-socket-proxy this reaches already restricts to
# container inspect/lifecycle only, but scope this one further still.
_RECREATABLE_CONTAINERS = {"zenoh-admin"}


def _recreate_container(name: str) -> dict:
    if name not in _RECREATABLE_CONTAINERS:
        return {"ok": False, "returncode": 400, "output": "unknown container"}
    try:
        result = subprocess.run(
            ["docker", "compose", "-f", str(ROOT / "compose" / "docker-compose.yml"),
             "--env-file", str(ENV_FILE), "up", "-d", name],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60, check=False,
        )
        output = (result.stdout + result.stderr).strip()
        return {"ok": result.returncode == 0, "returncode": result.returncode, "output": output[-8000:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": 124, "output": "container recreate timed out"}
    except OSError as exc:
        return {"ok": False, "returncode": 127, "output": str(exc)}


# The admin container used to reach Docker through a socket proxy with CONTAINERS=1 and POST=1, which also allowed creating a
# privileged container (host root) and returned every container's environment. It now asks this agent for exactly two things.
_STATE_SERVICES = ("zenoh-router", "zenoh-admin", "zenoh-admin-db")


def _container_states() -> dict:
    """Status and health of the pod's own containers (compose service name -> {status, health}); nothing else of theirs."""
    try:
        result = subprocess.run(["docker", "ps", "-a", "--format", '{{.Label "com.docker.compose.service"}}\t{{.State}}\t{{.Status}}'],
                                capture_output=True, text=True, timeout=15, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"ok": False, "output": str(exc), "containers": {}}
    states: dict[str, dict] = {}
    for line in result.stdout.splitlines():
        service, _, rest = line.partition("\t")
        status, _, text = rest.partition("\t")
        if service in _STATE_SERVICES and service not in states:
            health = ("unhealthy" if "(unhealthy)" in text else "healthy" if "(healthy)" in text
                      else "starting" if "health: starting" in text else "none")
            states[service] = {"status": status, "health": health}
    return {"ok": result.returncode == 0, "containers": {name: states.get(name, {"status": "not_found", "health": "none"}) for name in _STATE_SERVICES}}


def _restart_router() -> dict:
    """Restart the Zenoh router container (after a config apply); the only container the admin may restart."""
    try:
        result = subprocess.run(
            ["docker", "compose", "-f", str(ROOT / "compose" / "docker-compose.yml"), "--env-file", str(ENV_FILE), "restart", "-t", "15", "zenoh-router"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=90, check=False,
        )
        return {"ok": result.returncode == 0, "returncode": result.returncode, "output": (result.stdout + result.stderr).strip()[-4000:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": 124, "output": "router restart timed out"}
    except OSError as exc:
        return {"ok": False, "returncode": 127, "output": str(exc)}


def _netbird_peers() -> dict:
    """IP -> NetBird FQDN of this host's peers (and of itself), from the default daemon. Read-only; used to name routers in the topology."""
    try:
        result = subprocess.run(["netbird", "status", "--json"], capture_output=True, text=True, timeout=10, check=False)
        data = json.loads(result.stdout) if result.returncode == 0 else {}
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return {"ok": True, "peers": {}, "self": None}
    peers: dict[str, str] = {}
    entries = list((data.get("peers") or {}).get("details") or []) + [{"netbirdIp": data.get("netbirdIp"), "fqdn": data.get("fqdn")}]
    for item in entries:
        if not isinstance(item, dict):
            continue
        address, fqdn = item.get("netbirdIp"), item.get("fqdn")
        if isinstance(address, str) and isinstance(fqdn, str) and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", fqdn):
            peers[address.split("/")[0]] = fqdn.rstrip(".")
    own = data.get("fqdn")
    own = own.rstrip(".") if isinstance(own, str) and re.fullmatch(r"[A-Za-z0-9.-]{1,253}\.?", own) else None
    return {"ok": True, "peers": peers, "self": own}


_C2_SERVICES = {
    "tak": [("tak_layer", "push"), ("tak_alert_layer", "push"), ("tak-bridge", "pull")],
    "sitaware": [("sitaware-nvg-bridge", "pull"), ("nffi-bridge", "pull"), ("ffi-bridge", "pull"),
                 ("nffi_layer", "push"), ("ffi_layer", "push"), ("sitaware_layer", "push")],
}


def _host_of(value: str) -> str | None:
    """Host part of a URL or host:port setting; never the credentials, path or query."""
    text = value.strip()
    if not text:
        return None
    host = urlparse(text if "://" in text else f"//{text}").hostname
    return host if host and re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", host) else None


KLV_FRESH_S = float(os.environ.get("VIDEO_KLV_FRESH_S", "10"))


def _klv_latest() -> dict:
    """Newest decoded KLV per video-wall path (written by video_klv_bridge.py); a file older than KLV_FRESH_S is a stream that stopped."""
    out = {}
    folder = STATE_DIR / "video-klv"
    now = time.time()
    for entry in sorted(folder.glob("*.json"))[:50] if folder.is_dir() else []:
        try:
            data = json.loads(entry.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("path"), str) and now - float(data.get("at", 0)) <= KLV_FRESH_S:
            out[data["path"]] = data
    return out


def _c2_targets() -> dict:
    """The C2 systems this pod talks to (TAK Server, SitaWare), the host of each and which push/pull services run. Read-only; used by the topology map."""
    values = _read_env()
    hosts = {
        "tak": _host_of(values.get("TAK_HOST", "")),
        "sitaware": next((h for h in (_host_of(values.get(key, "")) for key in ("SITAWARE_URL", "NFFI_LAYER_CONNECT", "FFI_LAYER_CONNECT")) if h), None),
    }
    targets = []
    for kind, services in _C2_SERVICES.items():
        running = [{"name": name, "direction": direction, "running": bool(_service_status(name).get("running"))} for name, direction in services]
        if hosts[kind] or any(item["running"] for item in running):
            targets.append({"kind": kind, "host": hosts[kind], "services": running})
    return {"ok": True, "targets": targets}


def _action(name: str, action: str) -> dict:
    if name not in SERVICE_NAMES:
        return {"ok": False, "returncode": 400, "output": "unknown service"}
    # Stopping the router or the control agent severs the very connection this
    # request arrived on — you would turn yourself off and lose all control.
    # The UI hides the button; refuse it here too so a direct API call cannot.
    if action == "stop" and _KINDS[name] == "infrastructure":
        return {"ok": False, "returncode": 409,
                "output": "infrastructure services cannot be stopped from the control API"}
    if name == "admin-control" and action == "restart":
        return {"ok": False, "returncode": 409, "output": "restart the control agent from the host launcher"}
    if action in ("start", "restart"):
        # Refuse rather than spawn something that exits immediately and then
        # reports CRASHED with no explanation. The reason names the missing key.
        reason = _blocked_reason(name)
        if reason:
            return {"ok": False, "returncode": 409,
                    "output": f"{name} is not configured: {reason}"}
    if action == "start":
        result = _run_script(START_SCRIPT, ["--service", name])
        if result["ok"] and _service_status(name)["running"]:
            current = _selected()
            if name not in current:
                _write_selected(current + [name])
    elif action == "stop":
        result = _run_script(STOP_SCRIPT, [name])
        if result["ok"] or not _service_status(name)["running"]:
            current = [item for item in _selected() if item != name]
            _write_selected(current)
    elif action == "restart":
        stopped = _run_script(STOP_SCRIPT, [name])
        if not stopped["ok"] and _service_status(name)["running"]:
            return stopped
        result = _run_script(START_SCRIPT, ["--service", name])
        if result["ok"] and _service_status(name)["running"]:
            current = _selected()
            if name not in current:
                _write_selected(current + [name])
        result["output"] = (stopped.get("output", "") + "\n" + result.get("output", "")).strip()[-8000:]
    else:
        return {"ok": False, "returncode": 400, "output": "action must be start, stop, or restart"}
    return result


# WebUI list of TAK servers (zenoh-admin/api/tak_servers.py), one row each. Every enabled row
# becomes one or more processes ("units": `out`, optional `in` and `alerts`), named
# ep-<kind>-<row name>-<role> for their pid, hash and log files. The `ep-` prefix keeps them apart from the fixed services
# (tak_layer.pid). The SitaWare feeds (api/sitaware_targets.py) are a second list: one process per feed, named by its id. Reconciled on every list change, at start, and every 60 s, which also restarts a dead one.
ENDPOINT_MANIFESTS = {
    "tak": STATE_DIR / "zenoh" / "tak-servers.json",
    "sitaware-egress": SITAWARE_EGRESS_MANIFEST_PATH,
}
_TAK_BRIDGE_SCRIPT = ROOT / "compose" / "bridges" / "vendors" / "tak" / "tak_bridge.py"
_TAK_ALERT_SCRIPT = ROOT / "compose" / "layers" / "vendors" / "tak" / "tak_alert_layer.py"
_ENDPOINT_LOCK = threading.Lock()
_ENDPOINT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def _row_key(kind: str, row: dict) -> str:
    return str(row.get("id" if kind == "sitaware-egress" else "name", ""))


def _unit_prefix(kind: str) -> str:
    return "sitaware-egress-" if kind == "sitaware-egress" else f"ep-{kind}-"


def _unit_name(kind: str, row: dict, role: str) -> str:
    return _unit_prefix(kind) + _row_key(kind, row) + ("" if kind == "sitaware-egress" else f"-{role}")


def _read_endpoint_manifest(kind: str) -> list[dict]:
    try:
        rows = json.loads(ENDPOINT_MANIFESTS[kind].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(rows, dict):
        rows = rows.get("rows")
    return [r for r in rows if isinstance(r, dict) and _ENDPOINT_NAME_RE.fullmatch(_row_key(kind, r))] if isinstance(rows, list) else []


def _sitaware_egress_env(target: dict) -> dict:
    """Address and login of one feed. The certificate, the limits and the rest are the same for every feed and come from compose/.env."""
    try:
        login = json.loads(SITAWARE_EGRESS_SECRET_PATH.read_text(encoding="utf-8")).get(target["id"]) or {}
    except (OSError, ValueError, AttributeError):
        login = {}
    return {"SITAWARE_HQ_NVG_BIND": target.get("bind") or "0.0.0.0", "SITAWARE_HQ_NVG_PORT": str(target["port"]),
            "SITAWARE_HQ_NVG_PATH": target.get("path") or "/nvg", "SITAWARE_LATENCY_NAME": f"sitaware_layer-{target.get('name') or target['id']}",
            "SITAWARE_HQ_NVG_USER": login.get("username", ""), "SITAWARE_HQ_NVG_PASS": login.get("password", "")}


def _endpoint_units(kind: str, row: dict) -> list[tuple[str, list[str], dict]]:
    """(role, argv, extra env) for one row. Raises ValueError when the row cannot run (shown as `blocked`)."""
    py = str(_SITAWARE_VENV_PYTHON)
    if kind == "sitaware-egress":
        if not row.get("port"):
            raise ValueError("no port configured")
        return [("feed", [py, str(_SITAWARE_LAYER_SCRIPT), "--direction", "out"], _sitaware_egress_env(row))]
    hosts = [h for h in (row.get("host"), row.get("host_fallback")) if h]
    if not hosts:
        raise ValueError("no address")
    common = [a for h in hosts for a in ("--host", str(h))] + ["--port", str(row.get("port") or 8089)]
    if row.get("tls", True):
        cert = row.get("cert") or os.environ.get("TAK_CERT", "")
        key = row.get("key") or os.environ.get("TAK_KEY", "")
        ca = row.get("ca") or os.environ.get("TAK_CA", "")
        if not (cert and key and ca):
            raise ValueError("no TAK certificate: upload one on this row, or the gateway's TAK package")
        common += ["--tls", "--cert", cert, "--key", key, "--ca", ca]
        if row.get("server_name"):
            common += ["--tls-server-name", str(row["server_name"])]
    # Each server keeps its own trail file, latency name and stats files (fixed names with one TAK server). No TAK_FEED_ID: the feed
    # lease is keyed on the server's TLS fingerprint, which two gateways dialling one server by different addresses share.
    # TAK_TLS / TAK_INGEST_TLS follow the row because the scripts default --tls from them, so a row without TLS needs "0".
    tls = "1" if row.get("tls", True) else "0"
    env = {"TAK_LATENCY_NAME": f"tak_layer-{row['name']}", "TAK_TLS": tls, "TAK_INGEST_TLS": tls,
           "TAK_TRAIL_STATE": str(STATE_DIR / f"tak-trails-{row['name']}.json"), "TAK_ROW": row["name"]}
    units = [("out", [py, str(_TAK_BRIDGE_SCRIPT), "--direction", "out", *common], env)]
    if row.get("receive"):
        units.append(("in", [py, str(_TAK_BRIDGE_SCRIPT), "--direction", "in", *common], env))
    if row.get("alerts", True):
        units.append(("alerts", [py, str(_TAK_ALERT_SCRIPT), *common], env))
    return units


def _endpoint_pid(unit: str, script: str) -> int | None:
    try:
        pid = int((PID_DIR / f"{unit}.pid").read_text(encoding="utf-8").strip())
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
    except (OSError, ValueError):
        return None
    return pid if script in cmdline else None   # a reused PID runs something else


def _endpoint_stop(unit: str) -> None:
    try:
        os.kill(int((PID_DIR / f"{unit}.pid").read_text(encoding="utf-8").strip()), signal.SIGTERM)
    except (OSError, ValueError):
        pass
    (PID_DIR / f"{unit}.pid").unlink(missing_ok=True)
    (PID_DIR / f"{unit}.hash").unlink(missing_ok=True)


def _reconcile_endpoints(kind: str) -> dict:
    with _ENDPOINT_LOCK:
        desired, blocked = {}, []
        for row in _read_endpoint_manifest(kind):
            if not row.get("enabled", True):
                continue
            try:
                for role, argv, env in _endpoint_units(kind, row):
                    desired[_unit_name(kind, row, role)] = (argv, env)
            except (KeyError, ValueError) as exc:
                blocked.append({"name": row.get("name"), "reason": str(exc)})
        started, stopped, unchanged = [], [], []
        PID_DIR.mkdir(parents=True, exist_ok=True)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        for pid_file in PID_DIR.glob(f"{_unit_prefix(kind)}*.pid"):
            if pid_file.stem not in desired:
                _endpoint_stop(pid_file.stem)
                stopped.append(pid_file.stem)
        for unit, (argv, env) in desired.items():
            try:
                code = hashlib.sha256(Path(argv[1]).read_bytes()).hexdigest()   # an update to the script restarts its rows
            except OSError:
                code = ""
            digest = hashlib.sha256(json.dumps([argv, env, code], sort_keys=True).encode()).hexdigest()
            pid = _endpoint_pid(unit, argv[1])
            try:
                current = (PID_DIR / f"{unit}.hash").read_text(encoding="utf-8").strip()
            except OSError:
                current = None
            if pid is not None and current == digest:
                unchanged.append(unit)
                continue
            if pid is not None:
                _endpoint_stop(unit)
            try:
                with (LOG_DIR / f"{unit}.log").open("ab") as log_handle:
                    process = subprocess.Popen([str(_CONFINE), unit, *argv], cwd=str(ROOT / "compose"), env={**os.environ, **env},
                                               stdin=subprocess.DEVNULL, stdout=log_handle, stderr=subprocess.STDOUT,
                                               start_new_session=True)
            except OSError as exc:
                blocked.append({"name": unit, "reason": str(exc)})
                continue
            (PID_DIR / f"{unit}.pid").write_text(str(process.pid), encoding="utf-8")
            (PID_DIR / f"{unit}.hash").write_text(digest, encoding="utf-8")
            started.append(unit)
        return {"ok": True, "started": started, "stopped": stopped, "unchanged": unchanged, "blocked": blocked}


def _endpoint_statuses(kind: str) -> dict:
    """{row name (SitaWare: id): {role: {"running": bool, "pid": int | None}}} for the rows in the list."""
    statuses: dict = {}
    for row in _read_endpoint_manifest(kind):
        try:
            units = _endpoint_units(kind, row)
        except (KeyError, ValueError) as exc:
            statuses[_row_key(kind, row)] = {"error": str(exc)}
            continue
        statuses[_row_key(kind, row)] = {
            role: {"running": (pid := _endpoint_pid(_unit_name(kind, row, role), argv[1])) is not None, "pid": pid}
            for role, argv, _ in units}
    return statuses


def _endpoint_watch() -> None:
    while True:
        time.sleep(60)
        for kind in ENDPOINT_MANIFESTS:
            try:
                _reconcile_endpoints(kind)
            except Exception as exc:  # noqa: BLE001 — one bad list must not stop the watch
                print(f"[admin-control] {kind} endpoint reconcile failed: {exc!r}", flush=True)


def _tail_lines(path: Path, limit: int = 200) -> list[str]:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            end = handle.tell()
            handle.seek(max(0, end - LOG_TAIL_BYTES))
            if handle.tell() > 0:
                handle.readline()
            return handle.read().decode("utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []


_ZENOH_VALIDATE_SCRIPT = r"""
set -eu
base="$(mktemp /tmp/efdi-zenoh-check.XXXXXX)"
candidate="${base}.json5"
mv "$base" "$candidate"
trap 'rm -f "$candidate"' EXIT
cat > "$candidate"
/usr/local/bin/zenohd -c "$candidate" \
  --cfg=listen/endpoints:[] \
  --cfg=connect/endpoints:[] \
  --cfg=scouting/multicast/enabled:false \
  --cfg=plugins_loading/enabled:false &
validator_pid=$!
sleep 2
if kill -0 "$validator_pid" 2>/dev/null; then
  kill "$validator_pid"
  wait "$validator_pid" || true
  exit 0
fi
wait "$validator_pid"
"""


def _validate_router_config(config: str) -> dict:
    """Run the pinned Zenoh binary as a disconnected preflight validator.

    The command, image target, and overrides are fixed here. The candidate is
    supplied only on stdin, so a WebUI value can never become a shell argument.
    Listeners, uplinks, scouting, and plugins are disabled for the probe; a
    successful two-second startup proves Zenoh accepted the complete schema
    without creating another fabric participant.
    """
    encoded = config.encode("utf-8")
    if not encoded or len(encoded) > CONFIG_VALIDATE_MAX_BYTES:
        return {
            "ok": False,
            "returncode": 400,
            "output": f"candidate must be 1-{CONFIG_VALIDATE_MAX_BYTES} UTF-8 bytes",
        }
    try:
        result = subprocess.run(
            ["docker", "exec", "-i", SHELL_CONTAINER, "/bin/sh", "-c", _ZENOH_VALIDATE_SCRIPT],
            input=encoded,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": 124, "output": "Zenoh config preflight timed out"}
    except OSError as exc:
        return {"ok": False, "returncode": 127, "output": str(exc)}
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    if result.returncode == 0:
        output = "Zenoh 1.10.2 accepted the candidate configuration"
    else:
        output = output[-8000:]
        if not output.strip():
            # zenohd (or docker exec itself) can exit non-zero with nothing on
            # stdout/stderr — e.g. the binary or its shared libs are missing
            # inside the container. An empty detail string here used to reach
            # the WebUI as a bare, undiagnosable "Request failed (HTTP 422)".
            output = f"Zenoh config preflight exited {result.returncode} with no output"
    return {"ok": result.returncode == 0, "returncode": result.returncode, "output": output}


def _pki_status() -> dict:
    configured = bool(
        ROUTER_CA_CERT_PATH
        and ROUTER_CA_KEY_PATH
        and ROUTER_CA_CERT_PATH.is_file()
        and ROUTER_CA_KEY_PATH.is_file()
    )
    if not configured:
        return {
            "configured": False,
            "available": False,
            "issuer": None,
            "expires_at": None,
            "path_length": None,
            "step_ca_available": False,
        }
    try:
        subject = subprocess.run(
            ["openssl", "x509", "-in", str(ROUTER_CA_CERT_PATH), "-noout", "-subject", "-nameopt", "RFC2253"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip().removeprefix("subject=")
        expires_at = subprocess.run(
            ["openssl", "x509", "-in", str(ROUTER_CA_CERT_PATH), "-noout", "-enddate"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip().removeprefix("notAfter=")
        cert_public = subprocess.run(
            ["openssl", "x509", "-in", str(ROUTER_CA_CERT_PATH), "-pubkey", "-noout"],
            capture_output=True, timeout=5, check=True,
        ).stdout
        key_public = subprocess.run(
            ["openssl", "pkey", "-in", str(ROUTER_CA_KEY_PATH), "-pubout"],
            capture_output=True, timeout=5, check=True,
        ).stdout
        certificate_text = subprocess.run(
            ["openssl", "x509", "-in", str(ROUTER_CA_CERT_PATH), "-noout", "-text"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout
        path_length_match = re.search(r"CA:TRUE\s*,\s*pathlen:(\d+)", certificate_text)
        path_length = int(path_length_match.group(1)) if path_length_match else None
        return {
            "configured": True,
            "available": cert_public == key_public,
            "issuer": subject,
            "expires_at": expires_at,
            "path_length": path_length,
            "step_ca_available": bool(
                STEP_CA_STATE_PATH
                and (STEP_CA_STATE_PATH / "config" / "ca.json").is_file()
                and (STEP_CA_STATE_PATH / "certs" / "intermediate_ca.crt").is_file()
                and (STEP_CA_STATE_PATH / "secrets" / "intermediate_ca_key").is_file()
            ),
        }
    except (OSError, subprocess.SubprocessError):
        return {
            "configured": True,
            "available": False,
            "issuer": None,
            "expires_at": None,
            "path_length": None,
            "step_ca_available": False,
        }


def _sign_transport_with_step_ca(csr_path: Path, cert_path: Path) -> dict | None:
    if not STEP_CA_STATE_PATH or not (STEP_CA_STATE_PATH / "config" / "ca.json").is_file():
        return None
    state = STEP_CA_STATE_PATH.resolve()
    work = csr_path.parent.resolve()
    try:
        result = subprocess.run(
            [
                "docker", "run", "--rm",
                "--user", f"{os.getuid()}:{os.getgid()}",
                "--entrypoint", "step",
                "-e", "STEPPATH=/home/step",
                "-v", f"{state}:/home/step",
                "-v", f"{work}:/work",
                _STEP_CA_IMAGE,
                "ca", "sign", "--offline", "--force",
                "--password-file", "/home/step/secrets/password",
                "--provisioner-password-file", "/home/step/secrets/provisioner-password",
                "--not-after", "24h",
                "/work/request.pem", "/work/certificate.pem",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0 or not cert_path.is_file():
            return {"ok": False, "output": "online leaf issuer rejected the transport CSR"}
        intermediate = (state / "certs" / "intermediate_ca.crt").read_text(encoding="utf-8")
        router_chain = (ROUTER_CA_CHAIN_PATH or ROUTER_CA_CERT_PATH).read_text(encoding="utf-8")
        certificate = cert_path.read_text(encoding="utf-8")
        serial = subprocess.run(
            ["openssl", "x509", "-in", str(cert_path), "-noout", "-serial"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip().removeprefix("serial=")
        return {
            "ok": True,
            "certificate": certificate,
            "chain": intermediate.rstrip() + "\n" + router_chain,
            "serial": serial,
            "issuer": "step-ca",
        }
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "output": "online leaf signing operation failed"}


def _sign_csr(
    csr_pem: str,
    common_name: str,
    profile: str,
    path_length: int,
    days: int,
    identity_uri: str | None = None,
) -> dict:
    status = _pki_status()
    if not status["available"]:
        return {"ok": False, "output": "router CA is unavailable or its certificate/key do not match"}
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,255}", common_name):
        return {"ok": False, "output": "common name contains unsupported characters"}
    if profile not in {"router-ca", "transport", "policy-signer"}:
        return {"ok": False, "output": "profile must be router-ca, transport, or policy-signer"}
    if not 0 <= path_length <= 8 or not 1 <= days <= 825:
        return {"ok": False, "output": "path length or lifetime is outside policy"}
    issuer_path_length = status.get("path_length")
    if profile == "router-ca" and (
        issuer_path_length is None or path_length >= issuer_path_length
    ):
        return {
            "ok": False,
            "output": "child CA delegation depth must be lower than the issuer certificate path length",
        }
    if len(csr_pem.encode("utf-8")) > 64 * 1024 or "BEGIN CERTIFICATE REQUEST" not in csr_pem:
        return {"ok": False, "output": "invalid or oversized CSR"}
    if identity_uri is None:
        identity_uri = f"spiffe://efdi.local/router/{quote(common_name, safe='')}"
    if not re.fullmatch(r"spiffe://[a-z0-9.-]{1,253}/router/[A-Za-z0-9._~%/-]{1,512}", identity_uri):
        return {"ok": False, "output": "identity URI is outside the router SPIFFE profile"}

    with tempfile.TemporaryDirectory(prefix="efdi-pki-") as directory:
        csr_path = Path(directory) / "request.pem"
        cert_path = Path(directory) / "certificate.pem"
        ext_path = Path(directory) / "extensions.cnf"
        csr_path.write_text(csr_pem, encoding="utf-8")
        try:
            verify = subprocess.run(
                ["openssl", "req", "-in", str(csr_path), "-noout", "-verify", "-subject", "-nameopt", "RFC2253", "-text"],
                capture_output=True, text=True, timeout=8, check=False,
            )
            if verify.returncode != 0:
                return {"ok": False, "output": "CSR proof-of-possession verification failed"}
            first_line = next((line.strip() for line in verify.stdout.splitlines() if line.strip().startswith("subject=")), "")
            if first_line != f"subject=CN={common_name}":
                return {"ok": False, "output": "CSR subject must contain only the invited common name"}
            if "ASN1 OID: prime256v1" not in verify.stdout and "NIST CURVE: P-256" not in verify.stdout:
                return {"ok": False, "output": "CSR must use an ECDSA P-256 key"}

            if profile == "transport" and STEP_CA_STATE_PATH:
                san = subprocess.run(
                    ["openssl", "req", "-in", str(csr_path), "-noout", "-ext", "subjectAltName"],
                    capture_output=True, text=True, timeout=5, check=False,
                )
                if san.returncode != 0 or f"URI:{identity_uri}" not in san.stdout:
                    return {"ok": False, "output": "transport CSR must contain the invited SPIFFE URI SAN"}
                step_result = _sign_transport_with_step_ca(csr_path, cert_path)
                if step_result is not None:
                    return step_result

            if profile == "router-ca":
                extensions = (
                    f"basicConstraints=critical,CA:TRUE,pathlen:{path_length}\n"
                    "keyUsage=critical,digitalSignature,keyCertSign,cRLSign\n"
                    f"subjectAltName=URI:{identity_uri}\n"
                    "subjectKeyIdentifier=hash\n"
                    "authorityKeyIdentifier=keyid,issuer\n"
                )
            elif profile == "transport":
                extensions = (
                    "basicConstraints=critical,CA:FALSE\n"
                    "keyUsage=critical,digitalSignature\n"
                    "extendedKeyUsage=serverAuth,clientAuth\n"
                    f"subjectAltName=URI:{identity_uri}\n"
                    "subjectKeyIdentifier=hash\n"
                    "authorityKeyIdentifier=keyid,issuer\n"
                )
            else:
                extensions = (
                    "basicConstraints=critical,CA:FALSE\n"
                    "keyUsage=critical,digitalSignature\n"
                    "extendedKeyUsage=1.3.6.1.4.1.55555.1.1\n"
                    f"subjectAltName=URI:{identity_uri}\n"
                    "subjectKeyIdentifier=hash\n"
                    "authorityKeyIdentifier=keyid,issuer\n"
                )
            ext_path.write_text(extensions, encoding="utf-8")
            sign = subprocess.run(
                [
                    "openssl", "x509", "-req", "-in", str(csr_path),
                    "-CA", str(ROUTER_CA_CERT_PATH), "-CAkey", str(ROUTER_CA_KEY_PATH),
                    "-set_serial", "0x" + secrets.token_hex(19), "-days", str(days), "-sha256",
                    "-extfile", str(ext_path), "-out", str(cert_path),
                ],
                capture_output=True, text=True, timeout=15, check=False,
            )
            if sign.returncode != 0:
                return {"ok": False, "output": "router CA rejected the CSR"}
            certificate = cert_path.read_text(encoding="utf-8")
            chain_path = ROUTER_CA_CHAIN_PATH or ROUTER_CA_CERT_PATH
            chain = chain_path.read_text(encoding="utf-8")
            serial = subprocess.run(
                ["openssl", "x509", "-in", str(cert_path), "-noout", "-serial"],
                capture_output=True, text=True, timeout=5, check=True,
            ).stdout.strip().removeprefix("serial=")
            return {"ok": True, "certificate": certificate, "chain": chain, "serial": serial}
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "output": "router CA signing operation failed"}


class Handler(BaseHTTPRequestHandler):
    server_version = "EFDIControl/1.0"

    def log_message(self, fmt: str, *args) -> None:
        return

    def _authorized(self) -> bool:
        if not CONTROL_TOKEN:
            return False
        header = self.headers.get("Authorization", "")
        # Constant-time compare, matching the shell listener's check below: a
        # plain `==` leaks how many leading bytes of the bearer token matched.
        return hmac.compare_digest(header, f"Bearer {CONTROL_TOKEN}")

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # The auto-refreshing UI routinely hangs up mid-response. The server
            # survives it, but if the error reaches socketserver.handle_error it
            # dumps a full traceback per disconnect — noise that would bury the
            # real cause the next time the agent actually dies.
            self.close_connection = True

    def _text(self, status: int, body: str,
              content_type: str = "text/plain; charset=utf-8") -> None:
        data = body.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > 128 * 1024:
            raise ValueError("request body too large")
        raw = self.rfile.read(length)
        value = json.loads(raw.decode("utf-8")) if raw else {}
        if not isinstance(value, dict):
            raise ValueError("JSON object required")
        return value

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            self._json(401, {"detail": "control authorization failed"})
            return
        path = urlparse(self.path).path
        if path == "/v1/containers/states":
            self._json(200, _container_states())
            return
        if path == "/v1/catalog":
            self._json(200, {"services": [
                {
                    "name": name,
                    "group": group,
                    "description": description,
                    "source": SERVICE_SOURCES.get(name, ""),
                    "kind": _KINDS[name],
                }
                for name, group, description in SERVICE_SPECS
            ]})
            return
        if path == "/v1/runtime":
            values = _read_env()
            config = {
                key: ({"configured": bool(value)} if _is_secret(key) else value)
                for key, value in values.items() if _allowed_key(key)
            }
            self._json(200, {
                "services": [_service_status(name) for name, _, _ in SERVICE_SPECS],
                "selected_services": _selected(),
                "config": config,
                "editable_keys": sorted(EDITABLE_EXACT),
                "env_file": str(ENV_FILE),
                "control_port": CONTROL_PORT,
            })
            return
        if path == "/v1/selection":
            self._json(200, {"selected_services": _selected()})
            return
        if path == "/v1/pki/status":
            self._json(200, _pki_status())
            return
        if path == "/metrics":
            self._text(200, _prometheus_metrics(),
                       "text/plain; version=0.0.4; charset=utf-8")
            return
        if path == "/v1/sitaware-egress-targets/status":
            self._json(200, {key: roles["feed"] for key, roles in _endpoint_statuses("sitaware-egress").items() if "feed" in roles})
            return
        if path == "/v1/endpoints/tak/status":
            self._json(200, _endpoint_statuses("tak"))
            return
        match = re.fullmatch(r"/v1/logs/([a-z0-9_-]+)", path)
        if match and (match.group(1) in SERVICE_NAMES or re.fullmatch(r"ep-tak-[a-z0-9-]+", match.group(1))):
            lines = _tail_lines(LOG_DIR / f"{match.group(1)}.log")
            self._json(200, {"name": match.group(1), "lines": lines})
            return
        if path == "/v1/netbird/peers":
            self._json(200, _netbird_peers())
            return
        if path == "/v1/links":
            self._json(200, link_stats.read())
            return
        if path == "/v1/c2":
            self._json(200, _c2_targets())
            return
        if path == "/v1/klv":
            self._json(200, {"streams": _klv_latest()})
            return
        if path == "/v1/health-check":
            self._json(200, host_tasks.health_status(STATE_DIR))
            return
        if path == "/v1/backups":
            self._json(200, backup_run.listing(STATE_DIR))
            return
        if path == "/v1/release-follow":
            self._json(200, release_follow.status(ROOT, STATE_DIR))
            return
        if path == "/v1/vulns":
            self._json(200, vuln_scan.status(STATE_DIR))
            return
        self._json(404, {"detail": "not found"})

    def do_PUT(self) -> None:  # noqa: N802
        if not self._authorized():
            self._json(401, {"detail": "control authorization failed"})
            return
        path = urlparse(self.path).path
        if path == "/v1/selection":
            try:
                body = self._body()
                selected = body.get("selected_services")
                if not isinstance(selected, list):
                    raise ValueError("selected_services must be a list")
                cleaned = []
                for item in selected:
                    if not isinstance(item, str) or item not in SERVICE_NAMES:
                        raise ValueError(f"invalid selected service: {item}")
                    if item not in cleaned:
                        cleaned.append(item)
                _write_selected(cleaned)
                self._json(200, {"ok": True, "selected_services": _selected()})
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"detail": str(exc)})
            return
        if path != "/v1/config":
            self._json(404, {"detail": "not found"})
            return
        try:
            body = self._body()
            incoming = body.get("values")
            if not isinstance(incoming, dict) or len(incoming) > 200:
                raise ValueError("values must be an object with at most 200 keys")
            updates: dict[str, str] = {}
            for key, value in incoming.items():
                if not isinstance(key, str) or not KEY_RE.fullmatch(key) or not _allowed_key(key):
                    raise ValueError(f"unsupported configuration key: {key}")
                if value is None:
                    value = ""
                if isinstance(value, bool):
                    value = "1" if value else "0"
                elif isinstance(value, (int, float)):
                    value = str(value)
                elif not isinstance(value, str):
                    raise ValueError(f"configuration value for {key} must be scalar")
                if "\r" in value or "\n" in value:
                    raise ValueError(f"configuration value for {key} contains a newline")
                if key == "NAMESPACE_PREFIX" and not re.fullmatch(r"[A-Za-z0-9._/-]+", value):
                    raise ValueError("NAMESPACE_PREFIX contains unsupported characters")
                updates[key] = value
            _write_env(updates)
            self._json(200, {"ok": True, "updated": sorted(updates), "secret_keys": sorted(k for k in updates if _is_secret(k))})
        except (ValueError, json.JSONDecodeError) as exc:
            self._json(400, {"detail": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._json(401, {"detail": "control authorization failed"})
            return
        path = urlparse(self.path).path
        if path in ("/v1/health-check", "/v1/step-token"):
            try:
                body = self._body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"detail": str(exc)})
                return
            result = host_tasks.health_start(ROOT, STATE_DIR) if path == "/v1/health-check" else host_tasks.step_token(ROOT, body)
            self._json(200 if result["ok"] else 409, result if result["ok"] else {"detail": result["error"]})
            return
        if path == "/v1/backups":
            try:
                body = self._body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"detail": str(exc)})
                return
            if body.get("action") == "restore":
                result = backup_run.restore(ROOT, STATE_DIR, body.get("name"), body.get("passphrase"))
            else:
                result = backup_run.create(ROOT, STATE_DIR, body.get("passphrase"))
            self._json(200 if result["ok"] else 409, result if result["ok"] else {"detail": result["error"]})
            return
        if path == "/v1/release-follow":
            try:
                action = str(self._body().get("action", ""))
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"detail": str(exc)})
                return
            result = release_follow.request(ROOT, STATE_DIR, action)
            self._json(202 if result["ok"] else 409, result if result["ok"] else {"detail": result["error"]})
            return
        if path == "/v1/vulns/scan":
            if vuln_scan.start(ROOT, STATE_DIR):
                self._json(202, {"started": True})
            else:
                self._json(409, {"detail": "trivy is not installed or a scan is already running"})
            return
        if path == "/v1/router/validate-config":
            try:
                body = self._body()
                config = body.get("config")
                if not isinstance(config, str):
                    raise ValueError("config must be a string")
                result = _validate_router_config(config)
                # A rejected candidate is a successful control-agent request.
                # Keep HTTP 200 here so the admin API can distinguish a Zenoh
                # validation result from an unavailable host control agent.
                self._json(200, result)
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"detail": str(exc)})
            return
        if path == "/v1/pki/sign-csr":
            try:
                body = self._body()
                csr = body.get("csr")
                common_name = body.get("common_name")
                profile = body.get("profile")
                path_length = body.get("path_length", 0)
                days = body.get("days", 90)
                identity_uri = body.get("identity_uri")
                if not isinstance(csr, str) or not isinstance(common_name, str) or not isinstance(profile, str):
                    raise ValueError("csr, common_name, and profile must be strings")
                if not isinstance(path_length, int) or isinstance(path_length, bool):
                    raise ValueError("path_length must be an integer")
                if not isinstance(days, int) or isinstance(days, bool):
                    raise ValueError("days must be an integer")
                if identity_uri is not None and not isinstance(identity_uri, str):
                    raise ValueError("identity_uri must be a string")
                result = _sign_csr(
                    csr,
                    common_name,
                    profile,
                    path_length,
                    days,
                    identity_uri,
                )
                self._json(200, result)
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"detail": str(exc)})
            return
        if path == "/v1/sitaware-egress-targets/reconcile":
            self._json(200, _reconcile_endpoints("sitaware-egress"))
            return
        if path == "/v1/endpoints/tak/reconcile":
            self._json(200, _reconcile_endpoints("tak"))
            return
        if path == "/v1/containers/zenoh-router/restart":
            result = _restart_router()
            self._json(200 if result["ok"] else 409, {**result, "container": "zenoh-router", "action": "restart"})
            return
        match = re.fullmatch(r"/v1/containers/([a-z0-9_-]+)/recreate", path)
        if match:
            result = _recreate_container(unquote(match.group(1)))
            self._json(200 if result["ok"] else 409,
                       {**result, "container": match.group(1), "action": "recreate"})
            return
        match = re.fullmatch(r"/v1/services/([a-z0-9_-]+)/(start|stop|restart)", path)
        if not match:
            self._json(404, {"detail": "not found"})
            return
        name, action = match.groups()
        result = _action(unquote(name), action)
        self._json(200 if result["ok"] else 409, {**result, "service": name, "action": action,
                                                   "status": _service_status(name)})


def _read_shell_line(connection) -> bytes | None:
    data = bytearray()
    while len(data) < 4096:
        chunk = connection.recv(1)
        if not chunk:
            return None
        if chunk == b"\n":
            return bytes(data)
        data.extend(chunk)
    return None


class ShellHandler(socketserver.BaseRequestHandler):
    """Fixed-target, fixed-command break-glass shell for the admin UI.

    This is deliberately separate from the Docker API. The web container can
    restart/list containers through the limited Docker lifecycle proxy, while this
    host-side helper is the only component allowed to create the one approved
    `/bin/sh` exec in the configured Zenoh router.
    """

    def handle(self) -> None:
        if not CONTROL_TOKEN:
            return
        line = _read_shell_line(self.request)
        expected = f"EFDI-SHELL/1 {CONTROL_TOKEN}".encode()
        if line is None or not hmac.compare_digest(line, expected):
            return
        self.request.sendall(b"OK\n")
        master_fd, slave_fd = pty.openpty()
        try:
            process = subprocess.Popen(
                ["docker", "exec", "-i", "-t", SHELL_CONTAINER, "/bin/sh"],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                bufsize=0,
            )
        except OSError:
            os.close(master_fd)
            os.close(slave_fd)
            return
        os.close(slave_fd)

        def forward_input() -> None:
            try:
                while process.poll() is None:
                    data = self.request.recv(4096)
                    if not data:
                        break
                    os.write(master_fd, data)
            except (BrokenPipeError, OSError):
                pass

        def forward_output() -> None:
            try:
                while True:
                    data = os.read(master_fd, 4096)
                    if not data:
                        break
                    self.request.sendall(data)
            except (BrokenPipeError, OSError):
                pass

        input_thread = threading.Thread(target=forward_input, daemon=True)
        output_thread = threading.Thread(target=forward_output, daemon=True)
        input_thread.start()
        output_thread.start()
        input_thread.join(SHELL_MAX_SECONDS)
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        output_thread.join(5)
        try:
            os.close(master_fd)
        except OSError:
            pass


class ShellServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    for kind in ENDPOINT_MANIFESTS:
        try:
            print(f"[admin-control] {kind} endpoints reconciled at startup: {_reconcile_endpoints(kind)}", flush=True)
        except Exception as exc:  # noqa: BLE001 — must not block the control agent from starting
            print(f"[admin-control] {kind} endpoint startup reconcile failed: {exc!r}", flush=True)
    threading.Thread(target=_endpoint_watch, daemon=True).start()
    server = ThreadingHTTPServer((CONTROL_HOST, CONTROL_PORT), Handler)
    shell_server = None
    shell_thread = None
    if CONTROL_TOKEN:
        shell_server = ShellServer((SHELL_HOST, SHELL_PORT), ShellHandler)
        shell_thread = threading.Thread(target=shell_server.serve_forever, daemon=True)
        shell_thread.start()
        print(f"[admin-control] shell helper listening on {SHELL_HOST}:{SHELL_PORT}", flush=True)
    else:
        print("[admin-control] EFDI_CONTROL_TOKEN is unset — control and shell endpoints disabled", flush=True)
    print(f"[admin-control] listening on http://{CONTROL_HOST}:{CONTROL_PORT}", flush=True)

    # Make every exit observable. The agent was dying silently — an external
    # SIGTERM leaves no traceback, so the log could not tell a kill from a crash,
    # which is why the outage kept recurring without explanation. Now a signal
    # logs its name and a serve-loop crash logs its exception; either way there
    # is a breadcrumb, and the control port is closed cleanly instead of leaving
    # a half-open socket behind a stale pidfile.
    stop = threading.Event()

    def _handle_signal(signum: int, _frame) -> None:
        print(f"[admin-control] received {signal.Signals(signum).name} — shutting down",
              flush=True)
        stop.set()

    for _sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(_sig, _handle_signal)

    def _serve() -> None:
        try:
            server.serve_forever()
        except Exception as exc:  # noqa: BLE001 — a crash here must be logged, not silent
            print(f"[admin-control] control server exited abnormally: {exc!r}", flush=True)
        finally:
            stop.set()

    control_thread = threading.Thread(target=_serve, daemon=True)
    control_thread.start()
    vuln_scan.schedule(ROOT, STATE_DIR, stop)
    release_follow.schedule(ROOT, STATE_DIR, stop, settings=_read_env)

    try:
        stop.wait()
    finally:
        print("[admin-control] stopped", flush=True)
        server.shutdown()
        server.server_close()
        if shell_server is not None:
            shell_server.shutdown()
            shell_server.server_close()


if __name__ == "__main__":
    main()
