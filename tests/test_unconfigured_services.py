"""A selected service that nobody set up yet is no fault: what start.sh does not start, the check after an update does not ask for.
Seen on a new gateway: the update was good and ended with 1, because asterix had no port and tak_layer no address."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "control"))

import admin_control as services  # noqa: E402
import supervisor  # noqa: E402

START = (ROOT / "scripts/start.sh").read_text()
NAMES = [line.split("|")[0] for line in (ROOT / "compose/services.list").read_text().splitlines() if line and not line.startswith("#")]
# Their start is not a plain _start: a container, the agent and the supervisor themselves, the renewers (their own tests), a program that must be on the host.
OTHER = {"zenoh", "admin-control", "supervisor", "cert-renewer", "swarm-cert-renewer", "mediamtx", "video-zenoh-bridge", "video-autodetect", "video-klv"}
SETTINGS = {
    "nothing": {},
    "tak": {"TAK_HOST": "192.0.2.5"},
    "tak fallback": {"TAK_HOST_FALLBACK": "192.0.2.6"},
    "radar port": {"CAT48_PORT": "50048"},
    "radar over tcp": {"CAT21_PORT": "50021", "CAT21_TCP": "1"},
    "shared radar port": {"ASTERIX_PORT": "50000"},
    "shared radar port, no category": {"ASTERIX_PORT": "50000", "ASTERIX_CATEGORIES": " "},
    "other router": {"ASTERIX_ZENOH_UPSTREAM_ENDPOINT": "tcp/192.0.2.7:7447"},
    "tracker": {"CAT62_HOST": "192.0.2.8"},
    "tracker on this machine": {"CAT62_HOST": "127.0.0.1"},
    "tracker over udp": {"CAT62_UDP": "1"},
    "tracker port alone": {"CAT62_PORT": "50062"},
    "sitaware": {"NFFI_HOST": "192.0.2.9", "NFFI_PORT": "4000", "FFI_HOST": "192.0.2.9", "FFI_PORT": "4001", "SITAWARE_HQ_NVG_PORT": "8088"},
    "sitaware without a port": {"NFFI_HOST": "192.0.2.9", "FFI_HOST": "192.0.2.9"},
    "listen only": {"NFFI_LAYER_PORT": "4100", "FFI_LAYER_PORT": "4101"},
    "uav": {"STANAG4586_PROFILE": "legacy_ed3_approx", "STANAG4586_ZENOH_RAW": "1"},
    "uav, raw key off": {"STANAG4586_PROFILE": "legacy_ed3_approx", "STANAG4586_ZENOH_RAW": "0"},
}


def ask(tmp_path, settings):
    """{service: (svc_ready says yes, launch starts a process)}, from the functions of start.sh itself."""
    functions = "\n".join(re.findall(r"^[a-z_0-9]+\(\) \{.*?^\}$|^[A-Z_]+=\([0-9 ]+\)$", START.split("# ── Launch helpers")[0], re.S | re.M)
                          + re.findall(r"^(?:asterix_|_start_asterix|launch|tak_)[a-z_0-9]*\(\) \{.*?^\}$|^[A-Z0-9_]+=\([0-9 ]+\)$", START.split("# ── Launch helpers")[1], re.S | re.M))
    script = f'''PID_DIR="{tmp_path}"; COMPOSE_DIR="{ROOT}/compose"; R= YELLOW= DIM= GREEN= BOLD=
{functions}
_start() {{ echo "STARTED $1"; }}
for name in {" ".join(n for n in NAMES if n not in OTHER)}; do
    (svc_ready "$name") && ready=yes || ready=no
    started=$( (launch "$name") | grep -c "^STARTED") || true
    echo "$name $ready $started"
done'''
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                          env={"PATH": os.environ["PATH"], "EFDI_NONINTERACTIVE": "1", "PARTNER_NAMESPACE": "gateway1", **settings})
    assert done.returncode == 0 and not done.stderr, done.stderr
    rows = [line.split() for line in done.stdout.splitlines()]
    return {name: (ready == "yes", int(started) > 0) for name, ready, started in rows}


@pytest.mark.parametrize("settings", SETTINGS.values(), ids=SETTINGS)
def test_a_service_is_ready_exactly_when_the_launcher_starts_it(tmp_path, settings):
    got = ask(tmp_path, settings)
    # The other way round, a program without its settings starts, ends at once and leaves a pid file that says "died" (seen with ntfy-alerts).
    assert [name for name, (ready, started) in got.items() if ready != started] == []


def test_the_radar_and_tak_services_wait_for_their_setting(tmp_path):
    empty, tak, radar = (ask(tmp_path, SETTINGS[k]) for k in ("nothing", "tak", "radar port"))
    for name in ("tak_layer", "tak_alert_layer", "tak-bridge"):
        assert not empty[name][0] and tak[name] == (True, True), name
    assert not empty["asterix"][0] and radar["asterix"] == (True, True)
    assert empty["mqtt"] == (True, True)


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(services, "PID_DIR", tmp_path)
    monkeypatch.setattr(services, "_read_env", lambda: {})
    monkeypatch.setattr(services, "_selected", lambda: ["asterix", "tak_layer"])
    return tmp_path


def test_the_check_does_not_ask_for_a_service_without_a_setting(gateway, monkeypatch):
    monkeypatch.setattr(services, "_prereqs", lambda: {"asterix": (False, "no port"), "tak_layer": (False, "no address")})
    assert supervisor.missing() == []
    (gateway / "asterix-cat48.pid").write_text("999999999")         # its port was taken away: the pid file of the last run is still there
    assert supervisor.missing() == []


def test_the_check_still_fails_for_a_service_that_is_set_up_and_does_not_run(gateway, monkeypatch):
    monkeypatch.setattr(services, "_prereqs", lambda: {"asterix": (True, ""), "tak_layer": (True, "")})
    assert supervisor.missing() == ["asterix: stopped", "tak_layer: stopped"]


def test_a_receiver_that_runs_is_reported_also_without_its_setting(gateway, monkeypatch):
    monkeypatch.setattr(services, "_prereqs", lambda: {"asterix": (False, "no port")})
    (gateway / "asterix-cat48.pid").write_text(str(os.getpid()))
    assert services._service_status("asterix")["status"] == "running"


def with_settings(tmp_path, monkeypatch, settings):
    """The status as the agent sees it, with start.sh's own answer for these settings."""
    ready = ask(tmp_path, settings)
    monkeypatch.setattr(services, "PID_DIR", tmp_path)
    monkeypatch.setattr(services, "_read_env", lambda: settings)
    monkeypatch.setattr(services, "_prereqs", lambda: {name: (ok, "not set") for name, (ok, _) in ready.items()})
    return lambda name: services._service_status(name)["status"]


@pytest.mark.parametrize("name, settings", [
    ("nffi_layer", SETTINGS["listen only"]),
    ("ffi_layer", SETTINGS["listen only"]),
    ("nffi-bridge", SETTINGS["sitaware"]),
    ("ffi-bridge", SETTINGS["sitaware"]),
])
def test_a_feed_that_start_sh_starts_is_judged_by_its_process(tmp_path, monkeypatch, name, settings):
    status = with_settings(tmp_path, monkeypatch, settings)
    assert status(name) == "stopped"
    (tmp_path / f"{name}.pid").write_text("999999999")
    assert status(name) == "crashed"
    source = services.SERVICE_SOURCES[name]
    here = subprocess.Popen([sys.executable, "-c", "import sys; print(flush=True); sys.stdin.read()", source],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        here.stdout.readline()
        (tmp_path / f"{name}.pid").write_text(str(here.pid))
        assert status(name) == "running"
    finally:
        here.communicate()


@pytest.mark.parametrize("name", ["nffi_layer", "ffi_layer", "nffi-bridge", "ffi-bridge"])
def test_a_feed_without_its_settings_needs_config(tmp_path, monkeypatch, name):
    assert with_settings(tmp_path, monkeypatch, {})(name) == "needs-config"


def test_the_pid_file_of_a_service_that_is_not_set_up_goes_and_the_others_stay(tmp_path):
    """The supervisor and the updater read a pid file without a process as "it died": right for a service that is set up, wrong for one that is not."""
    for name in ("ntfy-alerts", "tak_layer", "mqtt"):
        (tmp_path / f"{name}.pid").write_text("999999999")
    here = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", str(ROOT / "compose/bridges/x.py")], stdin=subprocess.PIPE)
    (tmp_path / "cot-in.pid").write_text(str(here.pid))      # its port was taken away, and it still runs
    functions = "\n".join(re.findall(r"^[a-z_0-9]+\(\) \{.*?^\}$|^[A-Z0-9_]+=\([0-9 ]+\)$", START, re.S | re.M))
    script = f'SCRIPT_DIR="{ROOT}"; COMPOSE_DIR="{ROOT}/compose"; PID_DIR="{tmp_path}"; SERVICES=({" ".join(NAMES)})\n{functions}\nforget_unset_services'
    try:
        done = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, env={"PATH": os.environ["PATH"], "TAK_HOST": "192.0.2.5"})
    finally:
        here.communicate()
    assert done.returncode == 0 and not done.stderr, done.stderr
    assert sorted(p.stem for p in tmp_path.glob("*.pid")) == ["cot-in", "mqtt", "tak_layer"]
    assert "\nforget_unset_services\n" in START.split('"--check-all"')[1].split('"--service"')[0]      # before anything is started, also at boot and for one service
