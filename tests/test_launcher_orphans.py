"""stop.sh must not orphan a service that ignores SIGTERM, and start.sh must retire a
leftover copy of a service whose script moved (the duplicate-tak_layer incident)."""
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(shutil.which("bash") is None or not Path("/proc/self").exists(),
                                reason="needs bash and /proc")


def _alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:                                    # a zombie is dead for our purposes
        return Path("/proc/{}/stat".format(pid)).read_text().split()[2] != "Z"
    except OSError:
        return False


def _spawn(script_path, *args, ignore_term=False):
    trap = 'trap "" TERM; ' if ignore_term else ""
    proc = subprocess.Popen(["bash", "-c", trap + "while :; do sleep 0.2; done", str(script_path), *args],
                            start_new_session=True)
    time.sleep(0.3)                         # let bash install the trap before anyone signals it
    return proc


def _reap(*procs):
    for proc in procs:
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGKILL)
        proc.wait()


def test_stop_sh_kills_a_process_that_ignores_sigterm_before_dropping_its_pidfile(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "compose").mkdir()
    shutil.copy(ROOT / "scripts/stop.sh", tmp_path / "scripts/stop.sh")
    pid_dir = tmp_path / "state/.pids"
    pid_dir.mkdir(parents=True)
    stubborn = _spawn(tmp_path / "compose/svc.py", ignore_term=True)
    (pid_dir / "svc.pid").write_text(str(stubborn.pid))
    try:
        subprocess.run(["bash", str(tmp_path / "scripts/stop.sh"), "native"], check=True, timeout=30,
                       env={**os.environ, "POD_STATE_DIR": str(tmp_path / "state"), "STOP_GRACE_S": "1"},
                       capture_output=True)
        stubborn.wait(timeout=5)
        assert not _alive(stubborn.pid)
        assert not (pid_dir / "svc.pid").exists()
    finally:
        _reap(stubborn)


def _bash_functions(text, *names):
    out = []
    for name in names:
        match = re.search(r"^{}\(\) \{{.*?^\}}$".format(re.escape(name)), text, re.S | re.M)
        assert match, name
        out.append(match.group(0))
    return "\n".join(out)


def test_start_sh_retires_a_moved_copy_but_leaves_other_processes(tmp_path):
    compose = tmp_path / "compose"
    pid_dir = tmp_path / ".pids"
    pid_dir.mkdir()
    functions = _bash_functions((ROOT / "scripts/start.sh").read_text(), "_canon", "pid_claimed_by_other", "pid_has_args",
                                "stop_pid", "retire_moved_instances")
    old_copy = _spawn(compose / "layers/tak_layer.py", "--host", "a")
    same_path = _spawn(compose / "layers/vendors/tak/tak_layer.py", "--host", "a")   # the live service itself
    other_args = _spawn(compose / "layers/tak_layer.py", "--host", "b")
    other_name = _spawn(compose / "layers/other_layer.py", "--host", "a")
    try:
        script = 'COMPOSE_DIR="{}"; PID_DIR="{}"; DIM=""; R=""\n{}\nretire_moved_instances tak_layer ' \
                 "layers/vendors/tak/tak_layer.py --host a".format(compose, pid_dir, functions)
        subprocess.run(["bash", "-c", script], check=True, timeout=30, capture_output=True,
                       env={**os.environ, "STOP_GRACE_S": "1"})
        old_copy.wait(timeout=5)
        assert not _alive(old_copy.pid)
        assert _alive(same_path.pid) and _alive(other_args.pid) and _alive(other_name.pid)
    finally:
        _reap(old_copy, same_path, other_args, other_name)


def test_start_sh_stops_the_old_tak_layer_process_before_the_bridge_script_starts(tmp_path):
    compose = tmp_path / "compose"
    pid_dir = tmp_path / ".pids"
    pid_dir.mkdir()
    functions = _bash_functions((ROOT / "scripts/start.sh").read_text(), "pid_claimed_by_other", "stop_pid",
                                "retire_legacy_script")
    old = _spawn(compose / "layers/vendors/tak/tak_layer.py", "--host", "a")        # running since before the move
    bridge_in = _spawn(compose / "bridges/vendors/tak/tak_bridge.py", "--direction", "in")
    (pid_dir / "tak_layer.pid").write_text(str(old.pid))
    (pid_dir / "tak-bridge.pid").write_text(str(bridge_in.pid))
    try:
        script = 'COMPOSE_DIR="{}"; PID_DIR="{}"; DIM=""; R=""\n{}\nretire_legacy_script tak_layer'.format(
            compose, pid_dir, functions)
        subprocess.run(["bash", "-c", script], check=True, timeout=30, capture_output=True,
                       env={**os.environ, "STOP_GRACE_S": "1"})
        old.wait(timeout=5)
        assert not _alive(old.pid)
        assert _alive(bridge_in.pid)                                               # the inbound service is untouched
    finally:
        _reap(old, bridge_in)


def test_start_sh_never_starts_a_service_listed_in_efdi_disabled_services():
    functions = _bash_functions((ROOT / "scripts/start.sh").read_text(), "svc_disabled")
    script = functions + '\nfor n in oldsvc tak_alert_layer oldsvc2 tak_layer; do svc_disabled "$n" && echo "$n"; done; true'
    for value in ("oldsvc tak_alert_layer", "oldsvc,tak_alert_layer", "  oldsvc   tak_alert_layer "):
        out = subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True,
                             env={**os.environ, "EFDI_DISABLED_SERVICES": value}).stdout.split()
        assert out == ["oldsvc", "tak_alert_layer"]               # exact names only, not oldsvc2 or tak_layer
    unset = subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True,
                           env={k: v for k, v in os.environ.items() if k != "EFDI_DISABLED_SERVICES"}).stdout
    assert unset == ""


def test_start_sh_retires_the_old_sitaware_layer_script_but_not_another_script(tmp_path):
    compose = tmp_path / "compose"
    pid_dir = tmp_path / ".pids"
    pid_dir.mkdir()
    functions = _bash_functions((ROOT / "scripts/start.sh").read_text(), "pid_claimed_by_other", "stop_pid",
                                "retire_legacy_script")
    old = _spawn(compose / "layers/vendors/tak/systematic/sitaware_layer.py")       # the feed server from before the move
    other = _spawn(compose / "bridges/vendors/sitaware/sitaware_nvg_bridge.py")
    (pid_dir / "sitaware_layer.pid").write_text(str(old.pid))
    (pid_dir / "sitaware-nvg-bridge.pid").write_text(str(other.pid))
    try:
        script = 'COMPOSE_DIR="{}"; PID_DIR="{}"; DIM=""; R=""\n{}\nretire_legacy_script sitaware_layer'.format(
            compose, pid_dir, functions)
        subprocess.run(["bash", "-c", script], check=True, timeout=30, capture_output=True, env={**os.environ, "STOP_GRACE_S": "1"})
        old.wait(timeout=5)
        assert not _alive(old.pid) and _alive(other.pid)
    finally:
        _reap(old, other)


def test_stop_sh_can_stop_every_service_start_sh_starts():
    """A service stop.sh does not know keeps running after a Config apply, on the old settings."""
    started = set(re.findall(r"^\s*_start\s+([A-Za-z0-9_\-]+)\s", (ROOT / "scripts/start.sh").read_text(), re.M))
    listed = {line.split("|")[0] for line in (ROOT / "compose/services.list").read_text().splitlines() if "|" in line and line[0] != "#"}
    assert started and not {name for name in started - listed if not name.startswith("asterix-")}     # stop.sh asterix stops asterix-*


def _moved_install(tmp_path):
    """The install folder moved and the old path is a symlink to the new one (gateway4, 2026-12-10)."""
    real = tmp_path / "gateway"
    (real / "compose/bridges").mkdir(parents=True)
    (real / "scripts").mkdir()
    old = tmp_path / "efdi-router"
    old.symlink_to(real)
    return real, old


def test_start_sh_recognises_a_service_started_through_the_old_install_path(tmp_path):
    real, old = _moved_install(tmp_path)
    functions = _bash_functions((ROOT / "scripts/start.sh").read_text(), "_canon", "is_bridge_pid")
    running = _spawn(old / "compose/bridges/relay_bridge.py")
    try:
        script = 'COMPOSE_DIR="{}"; SCRIPT_DIR="{}"\n{}\nis_bridge_pid {} bridges/relay_bridge.py && echo same; ' \
                 'is_bridge_pid {} && echo efdi'.format(real / "compose", real, functions, running.pid, running.pid)
        out = subprocess.run(["bash", "-c", script], timeout=30, capture_output=True, text=True).stdout.split()
        assert out == ["same", "efdi"]
    finally:
        _reap(running)


def test_stop_sh_stops_a_service_started_through_the_old_install_path(tmp_path):
    real, old = _moved_install(tmp_path)
    shutil.copy(ROOT / "scripts/stop.sh", real / "scripts/stop.sh")
    pid_dir = real / "state/.pids"
    pid_dir.mkdir(parents=True)
    running = _spawn(old / "compose/svc.py")
    (pid_dir / "svc.pid").write_text(str(running.pid))
    try:
        subprocess.run(["bash", str(real / "scripts/stop.sh"), "native"], check=True, timeout=30,
                       env={**os.environ, "POD_STATE_DIR": str(real / "state"), "STOP_GRACE_S": "1"}, capture_output=True)
        running.wait(timeout=5)
        assert not _alive(running.pid)
    finally:
        _reap(running)


def _spawn_route(old):
    """A transformer route as start.sh starts it: the venv's python3 (a symlink) and compose/../transformer/main.py."""
    (old / "compose/venv/bin").mkdir(parents=True)
    (old / "compose/venv/bin/python3").symlink_to(shutil.which("python3"))
    (old.resolve() / "transformer").mkdir()
    return subprocess.Popen([str(old / "compose/venv/bin/python3"), "-c", "import time; time.sleep(60)",
                             str(old / "compose/../transformer/main.py"), "cat34@zenoh"], start_new_session=True)


def test_start_sh_recognises_a_transformer_route_through_the_old_install_path(tmp_path):
    # 2026-12-10: canonicalising the whole path sent compose/../transformer outside compose/ and the venv python3 to
    # /usr/bin, so the 15 routes looked foreign: stop.sh left them running and start.sh started second copies.
    real, old = _moved_install(tmp_path)
    functions = _bash_functions((ROOT / "scripts/start.sh").read_text(), "_canon", "is_bridge_pid")
    route = _spawn_route(old)
    time.sleep(0.3)
    try:
        script = 'COMPOSE_DIR="{}"; SCRIPT_DIR="{}"\n{}\nis_bridge_pid {} ../transformer/main.py && echo same; ' \
                 'is_bridge_pid {} && echo efdi'.format(real / "compose", real, functions, route.pid, route.pid)
        out = subprocess.run(["bash", "-c", script], timeout=30, capture_output=True, text=True).stdout.split()
        assert out == ["same", "efdi"]
    finally:
        _reap(route)


def test_stop_sh_stops_a_transformer_route_started_through_the_old_install_path(tmp_path):
    real, old = _moved_install(tmp_path)
    shutil.copy(ROOT / "scripts/stop.sh", real / "scripts/stop.sh")
    pid_dir = real / "state/.pids"
    pid_dir.mkdir(parents=True)
    route = _spawn_route(old)
    time.sleep(0.3)
    (pid_dir / "asterix-cat34.pid").write_text(str(route.pid))
    try:
        subprocess.run(["bash", str(real / "scripts/stop.sh"), "native"], check=True, timeout=30,
                       env={**os.environ, "POD_STATE_DIR": str(real / "state"), "STOP_GRACE_S": "1"}, capture_output=True)
        route.wait(timeout=5)
        assert not _alive(route.pid)
    finally:
        _reap(route)


def test_a_radar_receiver_that_is_switched_off_is_forgotten(tmp_path):
    """The supervisor starts the bundle again while one of its pid files names a dead process: a category taken off the list must not keep it busy."""
    gone = subprocess.Popen(["true"])
    gone.wait()
    (tmp_path / "asterix-cat62.pid").write_text(str(gone.pid))
    (tmp_path / "asterix-cat34-raw.pid").write_text(str(os.getpid()))
    functions = _bash_functions((ROOT / "scripts/start.sh").read_text(), "asterix_category_uses_raw", "_start_asterix_bundle")
    subprocess.run(["bash", "-c", f'PID_DIR="{tmp_path}"; YELLOW= R=\n{functions}\n_start_asterix_bundle'], check=True, capture_output=True, timeout=30,
                   env={"PATH": os.environ["PATH"]})
    assert [p.name for p in tmp_path.glob("*.pid")] == ["asterix-cat34-raw.pid"]
