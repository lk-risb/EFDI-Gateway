"""The supervisor brings back what died, also one receiver of the ASTERIX bundle, and never takes another service's process for the lost one."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "control"))

import admin_control as services  # noqa: E402
import supervisor  # noqa: E402

MAIN = str(ROOT / "compose" / ".." / "transformer" / "main.py")
SLEEP = "import time; time.sleep(60)"


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    """An empty PID folder, a launcher that only notes what it is asked to start, and real processes that look like services."""
    asked, processes = [], []
    monkeypatch.setattr(services, "PID_DIR", tmp_path)
    monkeypatch.setattr(services, "_blocked_reason", lambda name: "")
    monkeypatch.setattr(services, "_run_script", lambda script, args: asked.append(args[-1]) or {"ok": True, "output": ""})
    monkeypatch.setattr(supervisor, "_WAIT_S", 0.0)

    class Gateway:
        started, pids = asked, tmp_path

        @staticmethod
        def alive(route, pid_file=None, code=SLEEP, program=MAIN):
            process = subprocess.Popen([sys.executable, "-c", code, program, route], stdout=subprocess.PIPE, text=True)
            processes.append(process)
            while program.encode() not in Path(f"/proc/{process.pid}/cmdline").read_bytes():      # the kernel fills it in a moment after the start
                pass
            if pid_file:
                (tmp_path / f"{pid_file}.pid").write_text(str(process.pid))
            return process

        @staticmethod
        def dead(pid_file):
            gone = subprocess.Popen(["true"])
            gone.wait()
            (tmp_path / f"{pid_file}.pid").write_text(str(gone.pid))

    yield Gateway
    for process in processes:
        process.kill()
        process.wait()


def test_one_dead_receiver_of_the_bundle_is_started_again(gateway):
    """Seen after an update: the CAT-48 receiver did not start, the others ran, and the aircraft of the radar stayed away."""
    gateway.alive("cat34@zenoh", "asterix-cat34-raw")
    supervisor.sweep({}, False, False, False)
    assert gateway.started == []
    gateway.dead("asterix-cat48-raw")
    state = {}
    supervisor.sweep(state, False, False, False)
    assert gateway.started == ["asterix"]
    assert state["asterix"]["failures"] == 1                          # still dead: the next tries come at growing distances
    supervisor.sweep(state, False, False, False)
    assert gateway.started == ["asterix"]


def test_a_dead_translator_is_not_replaced_by_another_one(gateway):
    """All translators are the same program: only the route on the command line tells them apart."""
    gateway.alive("nffi")
    gateway.dead("geojson")
    supervisor.sweep({}, False, False, False)
    assert gateway.started == ["geojson"]


def test_a_child_of_a_service_is_not_the_lost_service(gateway):
    """The relay runs translators for its peers: such a process serves the peer."""
    child = f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {SLEEP!r}, {MAIN!r}, 'geojson']); print(p.pid, flush=True); p.wait()"
    relay = gateway.alive("", "relay-bridge", child, str(ROOT / "compose") + "/" + services.SERVICE_SOURCES["relay-bridge"])
    pid = int(relay.stdout.readline().split()[-1])      # where the services' own time stamps are on, the line starts with one
    try:
        gateway.dead("geojson")
        supervisor.sweep({}, False, False, False)
        assert gateway.started == ["geojson"]
    finally:
        subprocess.run(["kill", str(pid)], check=False)


def test_a_service_that_runs_without_its_pid_file_is_taken_over(gateway):
    lost = gateway.alive("geojson")
    gateway.dead("geojson")
    supervisor.sweep({}, False, False, False)
    assert gateway.started == [] and (gateway.pids / "geojson.pid").read_text().strip() == str(lost.pid)


def test_the_same_program_of_another_checkout_is_not_the_lost_service(gateway):
    gateway.alive("geojson", program="/another/checkout/compose/../transformer/main.py")
    gateway.dead("geojson")
    supervisor.sweep({}, False, False, False)
    assert gateway.started == ["geojson"]


@pytest.mark.parametrize("name", ["cert-renewer", "swarm-cert-renewer", "presence", "router-watchdog", "ntfy-alerts"])
def test_a_dead_helper_service_is_started_again(gateway, name):
    """Without its renewer a certificate runs out weeks later, and nobody had seen the renewer die."""
    gateway.dead(name)
    supervisor.sweep({}, False, False, False)
    assert gateway.started == [name]


def test_a_dead_listen_only_feed_is_started_again(gateway, monkeypatch):
    """It has a port and no address to connect to: start.sh starts it, so it is set up."""
    monkeypatch.setattr(services, "_read_env", lambda: {"NFFI_LAYER_PORT": "4100"})
    gateway.dead("nffi_layer")
    supervisor.sweep({}, False, False, False)
    assert gateway.started == ["nffi_layer"]


def test_the_supervisor_leaves_the_router_the_agent_and_itself_alone():
    assert set(services.SERVICE_NAMES) - set(supervisor.supervisable()) == {"zenoh", "admin-control", "supervisor"}


def test_the_check_names_what_should_run_and_does_not(gateway, monkeypatch):
    monkeypatch.setattr(services, "_selected", lambda: ["asterix", "cert-renewer", "mqtt", "presence", "zenoh"])
    monkeypatch.setattr(services, "_blocked_reason", lambda name: "NTFY_URL is not set" if name == "ntfy-alerts" else "")
    gateway.alive("cat34@zenoh", "asterix-cat34-raw")
    gateway.dead("asterix-cat48-raw")
    gateway.dead("cert-renewer")
    gateway.dead("ntfy-alerts")                       # not set up: no fault
    gateway.alive("mqtt", "mqtt")
    assert supervisor.missing() == ["asterix: degraded (asterix-cat48-raw)", "cert-renewer: crashed", "presence: stopped"]


def test_the_check_is_quiet_when_all_that_is_selected_runs(gateway, monkeypatch, capsys):
    monkeypatch.setattr(services, "_selected", lambda: ["mqtt"])
    monkeypatch.setattr(sys, "argv", ["supervisor.py", "--check"])
    gateway.alive("mqtt", "mqtt")
    assert supervisor.main() == 0 and capsys.readouterr().out == ""
    gateway.dead("mqtt")
    assert supervisor.main() == 1 and capsys.readouterr().out == "mqtt: crashed\n"
