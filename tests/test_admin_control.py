"""Bounded, localhost control-plane regression tests."""

import json
import os
import pathlib
import re
import shutil
import subprocess
from unittest.mock import patch
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MEDIAMTX = ROOT / "compose" / "bridges" / "vendors" / "mediamtx" / "mediamtx"
sys.path.insert(0, str(ROOT / "compose"))
sys.path.insert(0, str(ROOT / "compose" / "control"))

import admin_control  # noqa: E402
from admin_control import (  # noqa: E402
    CONFIG_VALIDATE_MAX_BYTES,
    LOG_TAIL_BYTES,
    _classify_sitaware_hq_nvg_health,
    _validate_router_config,
    _sign_csr,
    _tail_lines,
)


def nvg_health(
    *,
    successful: int = 0,
    unauthorized: int = 0,
    age: float | None = None,
    last_success: str | None = None,
    last_unauthorized: str | None = None,
) -> dict:
    return {
        "status": "ok",
        "tracks": 603,
        "feed_requests": {
            "successful_requests": successful,
            "unauthorized_requests": unauthorized,
            "last_successful_request": last_success,
            "last_unauthorized_request": last_unauthorized,
            "seconds_since_last_success": age,
        },
    }


def test_sitaware_hq_nvg_health_waits_for_first_client_pull():
    status, details = _classify_sitaware_hq_nvg_health(nvg_health())

    assert status == "waiting-for-client"
    assert details["tracks"] == 603
    assert details["successful_requests"] == 0


def test_sitaware_hq_nvg_health_reports_latest_auth_failure():
    status, details = _classify_sitaware_hq_nvg_health(
        nvg_health(
            successful=2,
            unauthorized=1,
            age=75.0,
            last_success="2026-07-21T05:00:00Z",
            last_unauthorized="2026-07-21T05:01:00Z",
        )
    )

    assert status == "auth-failed"
    assert details["unauthorized_requests"] == 1


def test_sitaware_hq_nvg_health_reports_connected_and_stale_clients():
    connected, _ = _classify_sitaware_hq_nvg_health(
        nvg_health(successful=1, age=10.0, last_success="2026-07-21T05:00:00Z")
    )
    stale, _ = _classify_sitaware_hq_nvg_health(
        nvg_health(successful=1, age=61.0, last_success="2026-07-21T05:00:00Z")
    )

    assert connected == "client-connected"
    assert stale == "client-stale"


def test_sitaware_hq_nvg_health_rejects_malformed_details():
    status, details = _classify_sitaware_hq_nvg_health(
        {"status": "ok", "tracks": "many", "feed_requests": {}}
    )

    assert status == "health-unavailable"
    assert details == {}


def test_log_tail_does_not_return_the_whole_file(tmp_path):
    path = tmp_path / "large.log"
    path.write_bytes(b"".join(f"line-{i}\n".encode() for i in range(100_000)))

    lines = _tail_lines(path)

    assert len(lines) == 200
    assert lines[0] == "line-99800"
    assert lines[-1] == "line-99999"
    assert LOG_TAIL_BYTES < path.stat().st_size


def test_router_config_preflight_passes_candidate_only_on_stdin():
    completed = type("Completed", (), {"returncode": 0, "stdout": b"details", "stderr": b""})()
    with patch("admin_control.subprocess.run", return_value=completed) as run:
        result = _validate_router_config('{mode:"router"}')

    assert result == {
        "ok": True,
        "returncode": 0,
        "output": "Zenoh 1.10.2 accepted the candidate configuration",
    }
    args = run.call_args.args[0]
    assert args[:5] == ["docker", "exec", "-i", "efdi-pod-zenoh-router", "/bin/sh"]
    assert '{mode:"router"}' not in args
    assert run.call_args.kwargs["input"] == b'{mode:"router"}'


def test_router_config_preflight_rejects_oversized_candidate_without_exec():
    with patch("admin_control.subprocess.run") as run:
        result = _validate_router_config("x" * (CONFIG_VALIDATE_MAX_BYTES + 1))

    assert result["ok"] is False
    assert result["returncode"] == 400
    run.assert_not_called()


def test_router_ca_signs_verified_p256_transport_csr(tmp_path, monkeypatch):
    ca_key = tmp_path / "ca-key.pem"
    ca_cert = tmp_path / "ca-cert.pem"
    leaf_key = tmp_path / "leaf-key.pem"
    leaf_csr = tmp_path / "leaf.csr"
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", ca_key], check=True)
    subprocess.run([
        "openssl", "req", "-new", "-x509", "-key", ca_key, "-sha256", "-days", "1",
        "-subj", "/CN=test-router-ca", "-out", ca_cert,
    ], check=True)
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", leaf_key], check=True)
    subprocess.run([
        "openssl", "req", "-new", "-key", leaf_key, "-subj", "/CN=child-1", "-out", leaf_csr,
    ], check=True)
    monkeypatch.setattr("admin_control.ROUTER_CA_KEY_PATH", ca_key)
    monkeypatch.setattr("admin_control.ROUTER_CA_CERT_PATH", ca_cert)
    monkeypatch.setattr("admin_control.ROUTER_CA_CHAIN_PATH", ca_cert)

    result = _sign_csr(leaf_csr.read_text(), "child-1", "transport", 0, 1)

    assert result["ok"] is True
    issued = tmp_path / "issued.pem"
    issued.write_text(result["certificate"])
    verification = subprocess.run(
        ["openssl", "verify", "-CAfile", ca_cert, issued],
        capture_output=True,
        text=True,
    )
    assert verification.returncode == 0, verification.stderr


def test_router_ca_rejects_csr_for_a_different_identity(tmp_path, monkeypatch):
    ca_key = tmp_path / "ca-key.pem"
    ca_cert = tmp_path / "ca-cert.pem"
    leaf_key = tmp_path / "leaf-key.pem"
    leaf_csr = tmp_path / "leaf.csr"
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", ca_key], check=True)
    subprocess.run([
        "openssl", "req", "-new", "-x509", "-key", ca_key, "-sha256", "-days", "1",
        "-subj", "/CN=test-router-ca", "-out", ca_cert,
    ], check=True)
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", leaf_key], check=True)
    subprocess.run([
        "openssl", "req", "-new", "-key", leaf_key, "-subj", "/CN=sibling", "-out", leaf_csr,
    ], check=True)
    monkeypatch.setattr("admin_control.ROUTER_CA_KEY_PATH", ca_key)
    monkeypatch.setattr("admin_control.ROUTER_CA_CERT_PATH", ca_cert)
    monkeypatch.setattr("admin_control.ROUTER_CA_CHAIN_PATH", ca_cert)

    result = _sign_csr(leaf_csr.read_text(), "child-1", "transport", 0, 1)

    assert result == {"ok": False, "output": "CSR subject must contain only the invited common name"}


def test_router_ca_enforces_issuer_path_length(tmp_path, monkeypatch):
    ca_key = tmp_path / "ca-key.pem"
    ca_cert = tmp_path / "ca-cert.pem"
    child_key = tmp_path / "child-key.pem"
    child_csr = tmp_path / "child.csr"
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", ca_key], check=True)
    subprocess.run([
        "openssl", "req", "-new", "-x509", "-key", ca_key, "-sha256", "-days", "1",
        "-subj", "/CN=bounded-router-ca", "-addext", "basicConstraints=critical,CA:TRUE,pathlen:1",
        "-out", ca_cert,
    ], check=True)
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", child_key], check=True)
    subprocess.run([
        "openssl", "req", "-new", "-key", child_key, "-subj", "/CN=efdi-ca-child", "-out", child_csr,
    ], check=True)
    monkeypatch.setattr("admin_control.ROUTER_CA_KEY_PATH", ca_key)
    monkeypatch.setattr("admin_control.ROUTER_CA_CERT_PATH", ca_cert)
    monkeypatch.setattr("admin_control.ROUTER_CA_CHAIN_PATH", ca_cert)

    rejected = _sign_csr(child_csr.read_text(), "efdi-ca-child", "router-ca", 1, 1)
    accepted = _sign_csr(child_csr.read_text(), "efdi-ca-child", "router-ca", 0, 1)

    assert rejected == {
        "ok": False,
        "output": "child CA delegation depth must be lower than the issuer certificate path length",
    }
    assert accepted["ok"] is True


def test_container_states_report_only_the_pod_containers_status_and_health():
    import admin_control
    listing = ("zenoh-router\trunning\tUp 2 minutes (healthy)\nzenoh-admin-db\trunning\tUp 3 minutes (health: starting)\n"
               "other-app\trunning\tUp 1 hour (unhealthy)\n")
    with patch.object(admin_control.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, listing, "")):
        states = admin_control._container_states()["containers"]
    assert states == {"zenoh-router": {"status": "running", "health": "healthy"},
                      "zenoh-admin": {"status": "not_found", "health": "none"},
                      "zenoh-admin-db": {"status": "running", "health": "starting"}}


def test_no_container_gets_the_docker_socket():
    """The admin used to reach Docker through a socket proxy with POST=1: that also allowed creating a privileged container (host root)."""
    compose = (ROOT / "compose" / "docker-compose.yml").read_text()
    assert "docker.sock" not in compose and "docker-socket-proxy" not in compose and "DOCKER_HOST" not in compose


@pytest.mark.skipif(not MEDIAMTX.exists() or not shutil.which("unshare"), reason="needs the mediamtx binary (scripts/install-mediamtx.sh) and unshare")
def test_mediamtx_really_applies_the_users_start_sh_gives_it(tmp_path):
    """Ask the real binary: it ignores a variable name it does not know, so matching the text of start.sh proves nothing."""
    start = (ROOT / "scripts" / "start.sh").read_text()
    env = dict(re.findall(r"(MTX_AUTHINTERNALUSERS_\w+)=(\S+)", start[start.index("        mediamtx)\n"):start.index("_start_bin mediamtx")]))
    env = {k: v.strip('"').replace("$MEDIAMTX_PUBLISH_PASS", "pub").replace("$MEDIAMTX_API_PASS", "api") for k, v in env.items()}
    (tmp_path / "mediamtx.yml").write_text((MEDIAMTX.parent / "mediamtx.yml").read_text())
    # A network namespace of its own (loopback only): nothing listens on this machine's addresses.
    script = f"ip link set lo up; '{MEDIAMTX}' mediamtx.yml >&2 & pid=$!; curl -s --retry 20 --retry-delay 1 --retry-connrefused " \
             "-u efdi-api:api http://127.0.0.1:9997/v3/config/global/get; kill $pid"
    run = subprocess.run(["unshare", "-rn", "sh", "-c", script], cwd=tmp_path, env={"PATH": os.environ["PATH"], **env},
                         capture_output=True, text=True, timeout=60)
    config = json.loads(run.stdout)
    # mediamtx lays the variables over its own default users, so a few default permissions stay: metrics and pprof are switched off and loopback only
    users = [(u["user"], {ip.split("/")[0] for ip in u["ips"]}, {p["action"] for p in u["permissions"]}) for u in config["authInternalUsers"]]
    assert users == [("any", set(), {"read", "playback"}),
                     ("any", {"127.0.0.1", "::1"}, {"publish", "metrics", "pprof"}),
                     ("efdi-pub", set(), {"publish"}),
                     ("efdi-api", {"127.0.0.1"}, {"api"})]
    assert not (config["moq"] or config["metrics"] or config["pprof"])


def test_mediamtx_api_needs_its_password_and_the_config_runs_no_command():
    """mediamtx v1.21.1 let any local process add a path whose runOnInit ran a command (checked 2026-12-18 on a throwaway instance)."""
    start = (ROOT / "scripts" / "start.sh").read_text()
    assert 'MTX_AUTHINTERNALUSERS_3_PASS="$MEDIAMTX_API_PASS"' in start and "MTX_AUTHINTERNALUSERS_3_PERMISSIONS_0_ACTION=api" in start
    assert 'mediamtx) [[ -n "${MEDIAMTX_API_PASS:-}" && -n "${MEDIAMTX_PUBLISH_PASS:-}" ]] && ! grep -qiE' in start   # never without them
    assert 'MTX_AUTHINTERNALUSERS_2_PASS="$MEDIAMTX_PUBLISH_PASS"' in start                       # publishing from outside needs it
    config = (ROOT / "compose" / "bridges" / "vendors" / "mediamtx" / "mediamtx.yml").read_text()
    assert "runon" not in config.lower() and "authinternalusers" not in config.lower()          # users come from the environment only
    for script in ("update.sh", "install.sh"):
        assert "MEDIAMTX_API_PASS" in (ROOT / "scripts" / script).read_text()
        assert "MEDIAMTX_PUBLISH_PASS" in (ROOT / "scripts" / script).read_text()


def test_every_service_but_the_infrastructure_can_be_stopped_from_the_console(monkeypatch):
    """The role was guessed from the script's folder: the decoders run ../transformer/main.py, so the console called them infrastructure and refused."""
    import admin_control
    monkeypatch.setattr(admin_control, "_run_script", lambda *a, **k: {"ok": True, "returncode": 0, "output": ""})
    monkeypatch.setattr(admin_control, "_write_selected", lambda *a: None)
    refused = {name for name, _, _ in admin_control.SERVICE_SPECS if admin_control._action(name, "stop")["returncode"] == 409}
    assert refused == {name for name, group, _ in admin_control.SERVICE_SPECS if group == "Infrastructure"}


def test_saving_a_selection_keeps_the_infrastructure_services(monkeypatch, tmp_path):
    """The console cannot take infrastructure off the selection, so a save must not drop it."""
    import admin_control
    state = tmp_path / "launcher-state.env"
    state.write_text("SELECTED_SERVICES=tak_layer,ntfy-alerts,presence,geojson\n")
    monkeypatch.setattr(admin_control, "LAUNCHER_STATE_FILE", state)
    admin_control._write_selected(["tak_layer"])
    assert set(state.read_text().strip().split("=")[1].split(",")) == {"tak_layer", "ntfy-alerts", "presence"}


def test_presence_is_announced_under_the_data_root():
    """The bare gateway name lies outside what the router's rules let anybody else read."""
    env = {**{k: v for k, v in os.environ.items() if k != "DATA_NAMESPACE_PREFIX"}, "PARTNER_NAMESPACE": "gateway1", "NAMESPACE_PREFIX": "xx/org",
           "PYTHONPATH": ":".join(str(ROOT / part) for part in ("transformer", "transformer/control", "compose", "compose/control"))}
    done = subprocess.run([sys.executable, "-c", "import presence; print(presence.SLOT)"], env=env, cwd=ROOT / "compose" / "control", capture_output=True, text=True)
    assert done.stdout.split()[-1:] == ["xx/org/gateway1"], done.stderr[-300:]


def test_a_new_prefix_goes_into_the_same_file(tmp_path, monkeypatch):
    """The console mounts these two files one by one and may write them through their group: a file put in their place is another file with another group,
    and the next Apply on the Config page answered "Permission denied"."""
    monkeypatch.setattr(admin_control, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(admin_control, "STATE_DIR", tmp_path)
    files = {"NAMESPACE_PREFIX": tmp_path / "namespace-prefix", "DATA_NAMESPACE_PREFIX": tmp_path / "data-topic-prefix"}
    for file in files.values():
        file.write_text("old/prefix/that/is/longer\n")
    before = [file.stat().st_ino for file in files.values()]
    admin_control._write_env({key: "xx/unit" for key in files})
    assert [file.read_text() for file in files.values()] == ["xx/unit\n"] * 2
    assert [file.stat().st_ino for file in files.values()] == before
