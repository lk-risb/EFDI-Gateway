"""Applying a router config: validate, write, restart, health check, roll back. The one local activation path."""

from __future__ import annotations

import errno
import os
import stat
import tempfile
import threading
import time

import json5
import zenoh
from fastapi import HTTPException

from . import router_config
from .control import _control

_CONFIG_APPLY_LOCK = threading.RLock()
LAST_KNOWN_GOOD_PATH = router_config.CONFIG_PATH + ".last-known-good"
_HEALTH_CHECK_TIMEOUT_S = 30
_HEALTH_CHECK_INTERVAL_S = 2
_MANAGEMENT_LINK_TIMEOUT_S = 60


def atomic_write(path: str, content: str) -> None:
    """Durably replace a state file without exposing readers to partial data."""
    if os.path.isdir(path):
        # Docker silently creates an empty directory here instead of erroring
        # when a bind-mount source file didn't exist at container start (see
        # docker-compose.yml — config.json5/namespace-prefix/data-topic-prefix
        # are all individually bind-mounted). Clear that stray artifact so the
        # real file this function is about to write can take its place.
        try:
            os.rmdir(path)
        except OSError as exc:
            raise OSError(f"{path} is a non-empty directory, not the expected file — refusing to write") from exc
    directory = os.path.dirname(path) or "."
    try:
        fd, temporary_path = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", dir=directory)
    except PermissionError:
        # Some mounted state files live at the filesystem root (for compatibility
        # with older deployments), but the container user cannot create temp files
        # in "/". Fall back to an in-place write when the target file already
        # exists and is writable.
        if not os.path.exists(path):
            raise
        with open(path, "w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        return
    try:
        if os.path.exists(path):
            os.fchmod(fd, stat.S_IMODE(os.stat(path).st_mode))
        with os.fdopen(fd, "w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.replace(temporary_path, path)
        except OSError as exc:
            # A single-file bind-mount cannot be renamed over — its target is a
            # mountpoint, so os.replace() raises EBUSY. mkstemp already proved
            # the directory is writable, so fall back to an in-place rewrite of
            # the mounted file (not atomic, but the only option for a mount).
            if exc.errno != errno.EBUSY or not os.path.exists(path):
                raise
            with open(path, "w") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.unlink(temporary_path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise


def _write_prefix_files(prefix: str, data_prefix: str) -> None:
    atomic_write(router_config.PREFIX_FILE, prefix + "\n")
    atomic_write(router_config.DATA_PREFIX_FILE, data_prefix + "\n")


def write_edge_roots(edge_routers: list[str] | None = None) -> None:
    """The list of edge routers for the bridges (protocols/vendors/random/edge_roots.py). Without an argument: the list of the running config, at the
    console's start, so a gateway that is only updated has the file too."""
    if edge_routers is None:
        try:
            edge_routers = router_config.read_fields().edge_routers
        except Exception:  # noqa: BLE001 — a new gateway has no config yet
            return
    path = os.path.join(os.path.dirname(router_config.CONFIG_PATH), "edge-roots")
    atomic_write(path, "".join(root + "\n" for root in edge_routers))
    os.chmod(path, 0o640)                            # the services are another user of the same group


def requires_remote_link(fields: router_config.ConfigFields) -> bool:
    return bool(fields.fabric_endpoints or fields.fabric_endpoint)


def restart_router_container() -> tuple[bool, str | None]:
    """Returns (restarted, restart_error) — restart_error is None on success. The host control agent restarts it: the admin has no
    Docker access of its own (a socket proxy that allowed POST also allowed creating a privileged container)."""
    try:
        _control("/v1/containers/zenoh-router/restart", method="POST", timeout=95)
        return True, None
    except HTTPException as exc:
        return False, str(exc.detail)


def router_is_healthy() -> bool:
    """Return true only when the managed router is running and healthy."""
    try:
        state = _control("/v1/containers/states").get("containers", {}).get("zenoh-router", {})
    except HTTPException:
        return False
    return state.get("status") == "running" and state.get("health") in ("healthy", "none")


def wait_for_router_health(timeout_s: int = _HEALTH_CHECK_TIMEOUT_S) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if router_is_healthy():
            return True
        time.sleep(_HEALTH_CHECK_INTERVAL_S)
    return False


def router_has_remote_router_link(fields: router_config.ConfigFields) -> bool:
    """Prove that the restarted router still has at least one router link.

    Container health alone only proves that Zenoh parsed and started. A router
    could be healthy while disconnected from its uplink. Query the local
    router's own admin record and require a live router/peer session before the
    activation is committed.
    """
    conf = zenoh.Config()
    conf.insert_json5("mode", '"client"')
    conf.insert_json5("connect/endpoints", json5.dumps([f"tcp/127.0.0.1:{fields.local_tcp_port}"]))
    session = None
    try:
        session = zenoh.open(conf)
        zids = list(session.info.routers_zid())
        if not zids:
            return False
        replies = list(session.get(f"@/{zids[0]}/router", target=zenoh.QueryTarget.ALL, timeout=3))
        for reply in replies:
            if not reply.ok:
                continue
            payload = json5.loads(bytes(reply.ok.payload).decode("utf-8"))
            sessions = payload.get("sessions", []) if isinstance(payload, dict) else []
            if any(
                isinstance(item, dict) and item.get("whatami") in {"router", "peer"}
                for item in sessions
            ):
                return True
    except Exception:
        return False
    finally:
        if session is not None:
            session.close()
    return False


def wait_for_remote_router_link(
    fields: router_config.ConfigFields,
    timeout_s: int = _MANAGEMENT_LINK_TIMEOUT_S,
) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if router_has_remote_router_link(fields):
            return True
        time.sleep(_HEALTH_CHECK_INTERVAL_S)
    return False


def validate_rendered_config(rendered: str) -> tuple[bool, str]:
    """Run the pinned Zenoh binary against a disconnected candidate config."""
    try:
        result = _control("/v1/router/validate-config", method="POST", body={"config": rendered})
    except HTTPException as exc:
        return False, str(exc.detail)
    if not isinstance(result, dict):
        return False, "Host control agent returned an unexpected response to the config preflight"
    ok = result.get("ok") is True
    detail = result.get("output")
    if not isinstance(detail, str) or not detail.strip():
        detail = "Zenoh config preflight returned an invalid or empty response"
    return ok, detail[:8000]


def apply_rendered_config(
    rendered: str,
    fields: router_config.ConfigFields,
    *,
    restart_native: bool,
    preserve_management: bool = False,
) -> dict:
    """Validate, atomically activate, health-check, and roll back a config.

    This is the one local activation path. The previous config and both
    namespace state files remain available until the new router is proven
    healthy, so a router never loses its last-known-good configuration to an
    invalid or non-starting candidate.
    """
    with _CONFIG_APPLY_LOCK:
        valid, validation_detail = validate_rendered_config(rendered)
        if not valid:
            return {
                "status": "rejected",
                "restarted": False,
                "rolled_back": False,
                "error": validation_detail,
                "native_process_restart_required": False,
                "native_process_restart_failures": [],
            }

        try:
            previous_config = router_config.read_text()
        except OSError as exc:
            return {
                "status": "rejected",
                "restarted": False,
                "rolled_back": False,
                "error": f"could not read current config: {exc}",
                "native_process_restart_required": False,
                "native_process_restart_failures": [],
            }
        previous_prefix = router_config.prefix()
        previous_publish_prefix = router_config.data_prefix()
        try:
            previous_fields = router_config.extract(previous_config)
        except Exception:  # noqa: BLE001 — an unreadable old config only means every owned value is rewritten below
            previous_fields = None
        env_updates = {
            "PARTNER_NAMESPACE": fields.partner_namespace,
            "NAMESPACE_PREFIX": fields.namespace_prefix,
            "DATA_NAMESPACE_PREFIX": fields.publish_prefix,
        }
        if previous_fields is None or fields.local_tcp_port != previous_fields.local_tcp_port:
            env_updates["ZENOH_LOCAL_ENDPOINT"] = f"tcp/127.0.0.1:{fields.local_tcp_port}"   # the loopback listener the services dial
        native_restart_required = (
            fields.namespace_prefix != previous_prefix
            or fields.publish_prefix != previous_publish_prefix
            or previous_fields is None
            or fields.partner_namespace != previous_fields.partner_namespace
            or fields.local_tcp_port != previous_fields.local_tcp_port
        )

        atomic_write(LAST_KNOWN_GOOD_PATH, previous_config)
        try:
            atomic_write(router_config.CONFIG_PATH, rendered)
            _write_prefix_files(fields.namespace_prefix, fields.publish_prefix)
        except OSError as exc:
            atomic_write(router_config.CONFIG_PATH, previous_config)
            _write_prefix_files(previous_prefix, previous_publish_prefix)
            return {
                "status": "rejected",
                "restarted": False,
                "rolled_back": True,
                "error": f"candidate write failed: {exc}",
                "native_process_restart_required": False,
                "native_process_restart_failures": [],
            }

        restarted, restart_error = restart_router_container()
        healthy = restarted and wait_for_router_health()
        management_connected = (
            not preserve_management
            or (healthy and wait_for_remote_router_link(fields))
        )
        if not healthy or not management_connected:
            atomic_write(router_config.CONFIG_PATH, previous_config)
            _write_prefix_files(previous_prefix, previous_publish_prefix)
            rollback_restarted, rollback_error = restart_router_container()
            rollback_healthy = rollback_restarted and wait_for_router_health()
            reason = restart_error or (
                "router did not re-establish a remote management link after restart"
                if healthy and not management_connected
                else "router did not become healthy after restart"
            )
            if not rollback_healthy:
                reason += f"; rollback restart failed: {rollback_error or 'router unhealthy'}"
            return {
                "status": "rolled_back" if rollback_healthy else "failed",
                "restarted": False,
                "rolled_back": rollback_healthy,
                "error": reason,
                "native_process_restart_required": False,
                "native_process_restart_failures": [],
            }

        native_failures = []
        try:
            write_edge_roots(fields.edge_routers)
        except OSError as exc:
            native_failures.append(f"list of edge routers not written: {exc}")
        if native_restart_required:
            # The Zenoh Router settings page owns these values: the services read them from the environment file, so write them there before
            # the restart (before this, a namespace or local-port change reached the router but not the services).
            try:
                _control("/v1/config", method="PUT", body={"values": env_updates})
            except Exception as exc:  # noqa: BLE001 — reported, the router is already healthy on the new config
                native_failures.append(f"environment file not updated: {exc}")
        if restart_native and native_restart_required:
            native_failures += restart_native_processes()
        return {
            "status": "applied",
            "restarted": True,
            "rolled_back": False,
            "error": None,
            "validation": validation_detail,
            "native_process_restart_required": native_restart_required,
            "native_process_restart_failures": native_failures,
        }


def restart_native_processes() -> list[str]:
    """Restart every currently running host process after a topic-root change."""
    try:
        runtime = _control("/v1/runtime")
    except Exception as exc:  # control failures are reported, not hidden
        return [f"host control unavailable: {exc}"]
    failures = []
    for service in runtime.get("services", []):
        name = service.get("name")
        if name in {"zenoh", "admin-control"} or not service.get("running"):
            continue
        try:
            result = _control(f"/v1/services/{name}/restart", method="POST")
        except Exception as exc:
            failures.append(f"{name}: {exc}")
            continue
        if not result.get("ok", False):
            failures.append(f"{name}: {result.get('output', 'restart failed')}")
    return failures
