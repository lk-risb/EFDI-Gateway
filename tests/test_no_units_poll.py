"""SitaWare 6.22 has no REST call for unit positions: the gateway has no units poll. The NVG feed to SitaWare (`--direction out`),
the NVG import and NFFI/FFI stay, and a gateway that still has the poll selected or running is cleaned up by its update."""
import os
import subprocess
import sys

import pytest

from test_launcher_orphans import ROOT, _alive, _bash_functions, _reap

sys.path.insert(0, str(ROOT / "compose"))
sys.path.insert(0, str(ROOT / "compose" / "control"))
import admin_control as ac  # noqa: E402

BRIDGE = "bridges/vendors/sitaware/sitaware_bridge.py"
START = (ROOT / "scripts/start.sh").read_text()


def test_the_console_has_no_units_poll():
    assert "sitaware" not in ac.SERVICE_NAMES and "sitaware" not in ac.SERVICE_SOURCES and "sitaware" not in ac.SERVICE_DIRECTION
    assert "sitaware" not in [name for name, _ in ac._C2_SERVICES["sitaware"]]
    assert not hasattr(ac, "_reconcile_sitaware_targets")
    for key in ("URL_FALLBACK", "URL_TAILSCALE", "API_PATH", "USER", "PASS", "POLL_S", "DISCOVER", "TLS_VERIFY"):
        assert not ac._allowed_key("SITAWARE_" + key), key
    # still read for the topology map's SitaWare host, and the NVG feed's own settings
    assert ac._allowed_key("SITAWARE_URL") and ac._allowed_key("SITAWARE_HQ_NVG_PORT")
    assert "sitaware_layer" in ac.SERVICE_NAMES and ac.SERVICE_DIRECTION["sitaware_layer"] == "out"
    assert "sitaware-nvg-bridge" in ac.SERVICE_NAMES


def test_the_api_has_no_ingress_routes():
    source = (ROOT / "compose/zenoh-admin/api/sitaware_targets.py").read_text()
    assert '"/ingress' not in source and '"/egress"' in source
    assert "SitawareIngressTarget" not in (ROOT / "compose/zenoh-admin/api/models.py").read_text()


def test_the_launcher_has_no_units_poll():
    assert "_start sitaware " not in START and "[sitaware]=" not in START
    assert "sitaware_bridge.py --direction in" not in START + (ROOT / "scripts/run_c2.py").read_text()
    assert "|sitaware|" not in (ROOT / "scripts/stop.sh").read_text()


def test_an_old_selection_of_the_poll_is_skipped(tmp_path, monkeypatch):
    state = tmp_path / "launcher-state.env"
    state.write_text("SELECTED_SERVICES=sitaware,sitaware_layer\n")
    monkeypatch.setattr(ac, "LAUNCHER_STATE_FILE", state)
    assert ac._selected() == ["sitaware_layer"]


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="needs /proc")
def test_start_sh_retires_a_running_poll_but_not_the_nvg_feed(tmp_path):
    compose = tmp_path / "compose"
    pid_dir = tmp_path / ".pids"
    pid_dir.mkdir()
    script = compose / BRIDGE
    functions = _bash_functions(START, "_canon", "stop_pid", "retire_units_poll")
    python = tmp_path / "python3"                                   # argv[0] of a real service is the venv's python
    python.symlink_to("/bin/bash")

    def spawn(*args):
        proc = subprocess.Popen([str(python), "-c", "while :; do sleep 0.2; done", str(script), *args], start_new_session=True)
        return proc

    old = spawn("--direction", "in")
    row = spawn("--direction", "in", "--discover")
    unflagged = spawn()                                             # from before --direction existed
    feed = spawn("--direction", "out", "--verbose")
    for name, proc in (("sitaware", old), ("sitaware-ingress-1", row), ("sitaware-egress-1", feed)):
        (pid_dir / (name + ".pid")).write_text(str(proc.pid))
    (pid_dir / "sitaware-ingress-1.hash").write_text("x")
    try:
        run = 'COMPOSE_DIR="{}"; PID_DIR="{}"; DIM=""; R=""\n{}\nretire_units_poll'.format(compose, pid_dir, functions)
        subprocess.run(["bash", "-c", run], check=True, timeout=30, capture_output=True, env={**os.environ, "STOP_GRACE_S": "1"})
        for proc in (old, row, unflagged):
            proc.wait(timeout=5)
            assert not _alive(proc.pid)
        assert _alive(feed.pid)
        assert sorted(p.name for p in pid_dir.iterdir()) == ["sitaware-egress-1.pid"]
    finally:
        _reap(old, row, unflagged, feed)


def test_start_sh_retires_the_poll_on_every_start():
    """`sitaware` is never started again, so the retirement cannot hang on `_start`: it runs before `--service` and the menu."""
    call = START.index("\nretire_units_poll\n")
    assert call < START.index('if [[ "${1:-}" == "--service" ]]')


def test_the_nvg_feed_and_the_nvg_import_still_work(monkeypatch):
    pytest.importorskip("zenoh")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(ROOT / d) for d in ("transformer", "transformer/control", "compose", "compose/generated"))}
    run = subprocess.run([sys.executable, str(ROOT / "compose" / BRIDGE), "--direction", "out", "--help"],
                         capture_output=True, text=True, timeout=60, env=env)
    assert run.returncode == 0 and "NVG pull feed" in run.stdout, run.stderr
    refused = subprocess.run([sys.executable, str(ROOT / "compose" / BRIDGE), "--direction", "in"],
                             capture_output=True, text=True, timeout=60, env=env)
    assert refused.returncode != 0 and "--direction" in refused.stderr

    monkeypatch.syspath_prepend(str(ROOT / "compose" / "bridges" / "vendors" / "sitaware"))
    import sitaware_nvg_bridge
    from protocols.vendors.random import gateway
    sent = []
    monkeypatch.setattr(gateway, "publish_dual", lambda session, prefix, track, message: sent.append((prefix, track["target_type"])))
    for sidc in ("SFGPU----------", "SHAPMF---------", "SNSPC----------"):
        sitaware_nvg_bridge.publish(None, {"sidc": sidc, "uid": "u", "callsign": "c", "lat_deg": 1.0, "lon_deg": 2.0},
                                    "sitaware-nvg-x", False)
    import sitaware_bridge
    root = sitaware_bridge.TOPIC_ROOT
    assert sent == [(root + "/land/sitaware-nvg-x/rest/friendly/unit", "unit"),
                    (root + "/air/sitaware-nvg-x/c2/hostile/aircraft", "aircraft"),
                    (root + "/sea/sitaware-nvg-x/rest/neutral/vessel", "vessel")]


def test_the_sitaware_card_counts_what_the_nvg_import_pulls():
    """The topology card's pull counter reads the files the import writes (the poll's were the only other ones)."""
    prefixes = (ROOT / "compose/zenoh-admin/api/downstream.py").read_text().split("_C2_PREFIX = ")[1].split("\n")[0]
    written = (ROOT / "compose" / "bridges/vendors/sitaware/sitaware_nvg_bridge.py").read_text()
    assert '"c2-sitaware-nvg-pull-"' in prefixes and 'record_in("c2-sitaware-nvg-pull-"' in written
