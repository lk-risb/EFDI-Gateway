"""compose/services.list is the one description of the native services: the launcher, stop.sh and the control agent all follow it."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIST = ROOT / "compose" / "services.list"
START = (ROOT / "scripts" / "start.sh").read_text()
ROWS = [line.split("|") for line in LIST.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
NAMES = [row[0] for row in ROWS]
# Processes of the asterix bundle: stop.sh and start.sh name them, they are not services of their own.
BUNDLE_CHILD = re.compile(r"asterix-(bridge|cat.*)")


def test_every_service_has_a_start_case_and_a_script():
    cases = set(re.findall(r"^        ([A-Za-z0-9_-]+)\)$", START.split("\nlaunch() {")[1].split("\n}\n")[0], re.M))
    assert set(NAMES) == cases
    for name, _, script, *_ in ROWS:
        if not script.startswith("(") and name != "mediamtx":          # managed by a container or a timer; mediamtx is downloaded
            assert (ROOT / "compose" / script).is_file(), (name, script)


def test_start_sh_starts_nothing_that_is_not_in_the_list_and_runs_the_listed_script():
    scripts = {row[0]: row[2] for row in ROWS}
    started = re.findall(r"^\s*_start(?:_bin)?\s+\"?([A-Za-z0-9_${}-]+)\"?\s+(\S+)", START, re.M)
    assert started
    for name, script in started:
        if BUNDLE_CHILD.fullmatch(name):
            continue
        assert name in scripts, name
        assert script == scripts[name], name


def test_the_old_lists_are_gone():
    assert not re.search(r"^SERVICES=\(\s*$\n\s*#|declare -A SVC_(CAT|DESC)=\(", START, re.M)


def test_the_console_shows_every_service():
    import admin_control
    assert [spec[0] for spec in admin_control.SERVICE_SPECS] == NAMES
    assert set(admin_control.SERVICE_SOURCES) == set(NAMES)


def test_the_supervisor_can_tell_what_to_restart():
    import supervisor
    names = supervisor.supervisable()
    assert "cap" in names and "tak_layer" in names and "zenoh" not in names


def _stop(name, tmp_path, running=()):
    """stop.sh in a copy of the repo; `running` are pid files of processes that are gone, so a stop only removes the file."""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "compose").mkdir()
    for script in ("stop.sh", "_services.sh"):
        shutil.copy(ROOT / "scripts" / script, tmp_path / "scripts")
    shutil.copy(LIST, tmp_path / "compose")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "docker").write_text("#!/bin/sh\n")
    (tmp_path / "bin" / "docker").chmod(0o755)
    pids = tmp_path / "state" / ".pids"
    pids.mkdir(parents=True)
    for service in running:
        (pids / f"{service}.pid").write_text("999999999")
    done = subprocess.run(["bash", str(tmp_path / "scripts" / "stop.sh"), name], capture_output=True, text=True, timeout=30,
                          env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "POD_STATE_DIR": str(tmp_path / "state")})
    assert done.returncode == 0, done.stdout
    return sorted(path.stem for path in pids.glob("*.pid"))


@pytest.mark.parametrize("name", NAMES)
def test_stop_sh_can_stop(name, tmp_path):
    assert _stop(name, tmp_path, ["other", name]) == ["other"] or name == "zenoh"      # the router is a container


BUNDLE = ["asterix-bridge", "asterix-cat34", "asterix-cat240", "asterix-cat48-raw"]


def test_stopping_asterix_stops_every_process_of_the_bundle(tmp_path):
    assert _stop("asterix", tmp_path, ["tak_layer", *BUNDLE]) == ["tak_layer"]


def test_stopping_the_protocols_stops_every_decoder_and_no_bridge(tmp_path):
    decoders = [row[0] for row in ROWS if row[1] == "Protocols"]
    assert {"cap", "mqtt", "geojson", "sapient"} <= set(decoders)
    assert _stop("protocols", tmp_path, ["tak_layer", *decoders, *BUNDLE]) == ["asterix-bridge", "tak_layer"]


def test_stopping_the_bridges_stops_the_asterix_bridge(tmp_path):
    assert _stop("bridges", tmp_path, ["tak_layer", "meteolt", *BUNDLE]) == sorted(["tak_layer", *BUNDLE[1:]])


def test_one_asterix_category_can_be_stopped_alone(tmp_path):
    assert _stop("asterix-cat240", tmp_path, ["asterix-cat240", "asterix-cat48"]) == ["asterix-cat48"]


GOOD = "a|Protocols|x.py|||A service\n"
BAD = ["b|Protocols|x.py||A service", "b|Protocols|x.py|||A|more", "b|Nonsense|x.py|||A", "b|Protocols|x.py|sideways||A",
       "b|Protocols|x.py||stop-all|A", "b|Protocols||||A", "b|Protocols|x.py|||", "b c|Protocols|x.py|||A", "a|Protocols|y.py|||Twice"]


def _bash_read(path):
    script = f'. "{ROOT}/scripts/_services.sh"; efdi_read_services "$1" || exit 1; echo "${{SERVICES[@]}}"'
    return subprocess.run(["bash", "-c", script, "-", str(path)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("bad", BAD)
def test_a_malformed_line_is_an_error_in_both_readers(bad, tmp_path):
    import admin_control
    path = tmp_path / "services.list"
    path.write_text("# comment\n\n" + GOOD + bad + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 4"):
        admin_control._read_services(path)
    done = _bash_read(path)
    assert done.returncode == 1 and "line 4" in done.stderr


def test_both_readers_read_the_same_names(tmp_path):
    import admin_control
    assert [row[0] for row in admin_control._read_services(LIST)] == NAMES == _bash_read(LIST).stdout.split()
    path = tmp_path / "services.list"
    path.write_text(GOOD.rstrip("\n"), encoding="utf-8")          # no final newline
    assert _bash_read(path).stdout.split() == ["a"]


def test_confine_and_health_exempt_the_same_services():
    """Literals on purpose: which services keep Docker is decided in the scripts, not in a data file."""
    lists = [re.search(r"(admin-control\|[a-z|-]+)\)", (ROOT / "scripts" / name).read_text()).group(1).split("|")
             for name in ("confine.sh", "health.sh")]
    assert lists[0] == lists[1] and set(lists[0]) <= {*NAMES, "edge-control"}      # the file is shared: edge-control is a service of EFDI-Edge


def test_the_listed_direction_is_the_one_start_sh_passes():
    passed = dict(re.findall(r"^\s*_start\s+(\S+)\s+\S+\s+--direction\s+(\w+)", START, re.M))
    assert passed == {row[0]: row[3] for row in ROWS if row[3]}
