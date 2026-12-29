"""scripts/confine.sh: a service that is taken over cannot reach Docker, sudo, the admin secrets or the program files."""

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKS = shutil.which("unshare") and subprocess.run(["unshare", "--user", "--map-current-user", "--keep-caps", "--mount", "true"], capture_output=True).returncode == 0
needs_namespaces = pytest.mark.skipif(not WORKS, reason="this system allows no user namespaces")

PROBE = """
import ctypes, json, os, socket, sys
out = {"env": sorted(k for k in os.environ if k.startswith(("ZENOH_ADMIN_", "EFDI_CONTROL"))), "cwd": os.getcwd(), "argv": sys.argv[1:], "pid": os.getpid()}
def try_to_write(path):
    try:
        with open(path, "a") as handle:
            handle.write("x")
    except OSError:
        pass
ctypes.CDLL(None).unshare(0x10020000)      # a namespace of its own gives back every capability, but not the hidden folders
ctypes.CDLL(None).umount2(b"/run", 2)
ctypes.CDLL(None).mount(None, b"/", None, 4128, None)
state = os.environ["POD_STATE_DIR"]
out["keys"] = [os.path.join(folder, name) for folder, _, names in os.walk(".") for name in names if name.endswith("-key.pem")]
out["compose"] = sorted(os.listdir("compose"))
for path in ("scripts/start.sh", "compose/.env", state + "/logs/x.log", state + "/.pids/x.pid", state + "/launcher-state.env", state + "/zenoh/allowed_signers", "compose/control/agent.py",
                            state + "/integrations/release/rules.json", state + "/stats/a.json", state + "/integrations/radar/sites.json", state + "/war-status.json",
                            os.path.expanduser("~/.bashrc")):
    try_to_write(path)
out["pki"] = os.listdir(state + "/pki")
out["run"] = [n for n in os.listdir("/run") if n != "systemd"]
s = socket.socket(socket.AF_UNIX)
try:
    s.connect("/var/run/docker.sock")
    out["docker"] = True
except OSError:
    out["docker"] = False
print(json.dumps(out))
"""


@pytest.fixture
def tree():
    with tempfile.TemporaryDirectory(dir="/var/tmp") as folder:      # not /tmp: a service gets an empty one of its own
        yield make_tree(pathlib.Path(folder) / "gateway")


def make_tree(root):
    for folder in ("scripts", "compose/bridges/vendors/mediamtx/recordings", "home", *(f"compose/state/{n}" for n in (
            "logs", ".pids", "zenoh", "pki", "stats", "integrations/release", "integrations/radar"))):
        (root / folder).mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "confine.sh", root / "scripts")
    (root / "scripts" / "start.sh").write_text("")
    (root / "compose" / ".env").write_text("ZENOH_ADMIN_SECRET_KEY=s\n")
    (root / "compose" / "state" / "launcher-state.env").write_text("")
    for key in ("compose/state/pki/policy-signer-key.pem", "compose/state/zenoh/tls/pod-key.pem", "compose/certs/identity/gateway-key.pem", "compose/state/certs/ca/efdi-ca-root-key.pem", "backup-pki/root-key.pem"):
        (root / key).parent.mkdir(parents=True, exist_ok=True)
        (root / key).write_text("k")
    (root / "compose" / "control").mkdir()
    (root / "compose" / "control" / "agent.py").write_text("")
    return root


def run(tree, name, cwd=None, **env):
    import json
    done = subprocess.Popen([str(tree / "scripts" / "confine.sh"), name, sys.executable, "-c", PROBE, "--port", "1"], cwd=cwd or tree, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, "PYTHONPATH": "", "HOME": str(tree / "home"), "POD_STATE_DIR": str(tree / "compose/state"), "EFDI_CONTROL_TOKEN": "t", "ZENOH_ADMIN_SECRET_KEY": "s",
                                 "EFDI_CERT_DIR": str(tree / "compose/certs/identity"), **env})
    out, err = done.communicate(timeout=30)
    assert done.returncode == 0, err
    changed = sorted(str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file() and p.read_text().endswith("x") and "confine" not in p.name)
    return json.loads(out), done.pid, changed          # changed: on the real disk, not in the empty folders the service was given


@needs_namespaces
def test_it_starts_a_service_inside_a_linux_container(tree):
    """There the numbers of the users differ from those the kernel writes in its mount table: a full remount gives such a number back and is refused."""
    env = {**os.environ, "HOME": str(tree / "home"), "POD_STATE_DIR": str(tree / "compose/state")}
    done = subprocess.run(["unshare", "--user", "--map-root-user", "bash", str(tree / "scripts" / "confine.sh"), "cot-in", "touch", str(tree / "compose/new")],
                          env=env, capture_output=True, text=True)
    assert "Read-only file system" in done.stderr, done.stderr                   # it ran, and compose/ is still closed


@needs_namespaces
def test_a_taken_over_service_reaches_neither_docker_nor_secrets_nor_the_program(tree):
    seen, pid, changed = run(tree, "cot-in")
    assert seen["docker"] is False and seen["run"] in ([], ["mount"])
    assert seen["env"] == [] and seen["keys"] == [] and seen["pki"] == [] and seen["compose"] == ["bridges", "control", "state"]
    assert changed == ["compose/state/integrations/radar/sites.json", "compose/state/stats/a.json", "compose/state/war-status.json"]      # only what services keep
    assert seen["pid"] == pid and seen["argv"] == ["--port", "1"] and seen["cwd"] == str(tree)              # pid files and stop.sh rely on this


@needs_namespaces
def test_a_settings_file_saved_later_stays_hidden(tree):
    """The console replaces compose/.env by a rename on every save: a mask on the file itself fell off then."""
    script = "import os, sys, time; print('up', flush=True); sys.stdin.readline(); print(os.path.exists('compose/.env'), os.path.exists('/run/docker.sock'))"
    service = subprocess.Popen([str(tree / "scripts" / "confine.sh"), "cot-in", sys.executable, "-c", script], cwd=tree, text=True, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": "", "HOME": str(tree / "home"), "POD_STATE_DIR": str(tree / "compose/state")})
    assert service.stdout.readline() == "up\n"
    (tree / "compose" / ".env.new").write_text("ZENOH_ADMIN_SECRET_KEY=new\n")
    os.replace(tree / "compose" / ".env.new", tree / "compose" / ".env")
    assert service.communicate("go\n", timeout=20)[0] == "False False\n"


@needs_namespaces
def test_the_one_service_that_keeps_a_file_beside_the_router_may_write_there(tree):
    seen, _, changed = run(tree, "sitaware-nvg-bridge")
    assert "compose/state/zenoh/allowed_signers" in changed and seen["docker"] is False


@needs_namespaces
def test_a_folder_that_goes_away_at_that_moment_does_not_stop_the_start(tree):
    """compose/generated.* is replaced when the message contracts change, which is right when an update starts everything."""
    gone, tools = tree / "compose" / "generated.old", tree / "tools"
    gone.mkdir()
    tools.mkdir()
    (tools / "mount").write_text(f"""#!/bin/bash
if [[ "$*" == *generated.old* ]]; then echo now >&2; while [ -e "$2" ]; do sleep 0.01; done; fi
exec {shutil.which("mount")} "$@"
""")
    (tools / "mount").chmod(0o755)
    service = subprocess.Popen([str(tree / "scripts" / "confine.sh"), "cot-in", "echo", "started"], cwd=tree, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env={**os.environ, "HOME": str(tree / "home"), "PATH": f"{tools}:{os.environ['PATH']}", "POD_STATE_DIR": str(tree / "compose/state")})
    assert service.stderr.readline() == "now\n"
    gone.rename(tree / "elsewhere")
    out, err = service.communicate(timeout=20)
    assert out == "started\n", err


@needs_namespaces
def test_a_service_started_from_a_folder_in_the_home_still_starts(tree):
    (tree / "home" / "work").mkdir()
    seen, *_ = run(tree, "cot-in", cwd=tree / "home" / "work")          # that folder is hidden from the service
    assert seen["cwd"] == str(tree)


# The launches that may go round confine.sh: they need Docker or more rights and read no data from outside.
UNCONFINED = r"admin_control\.py|supervisor\.py|renew-step-identities\.sh|setsid env -u"


def test_no_script_starts_a_service_program_round_it():
    program = re.compile(r'\$\{?COMPOSE_DIR\}?/|\$\{?(SCRIPT_DIR|ROOT)\}?/(compose|transformer)/|(\bpython3?|"\$PYTHON")\s+"?\$')
    offenders = []
    for script in sorted((ROOT / "scripts").rglob("*.sh")):
        if script.name == "confine.sh":
            continue
        for line in script.read_text().replace("\\\n", " ").splitlines():
            launches = re.search(r"(^|[\s(;])exec\s|(?<!&)&\s*$", line)
            if launches and not line.lstrip().startswith("#") and program.search(line) and "confine.sh" not in line and not re.search(UNCONFINED, line):
                offenders.append(f"{script.relative_to(ROOT)}: {' '.join(line.split())}")
    assert not offenders, "\n".join(offenders)


def test_every_service_starts_through_it():
    start = (ROOT / "scripts" / "start.sh").read_text()
    direct = [line.strip() for line in start.splitlines() if "exec setsid" in line and "confine.sh" not in line]
    assert len(direct) == 4 and all(re.search(UNCONFINED, line) for line in direct), direct
    control = (ROOT / "compose" / "control" / "admin_control.py").read_text()
    assert control.count("[str(_CONFINE), ") == 1      # every row of the console: TAK, SitaWare feeds


def test_the_list_of_services_with_more_rights_is_short_and_the_same_in_the_health_check():
    names = "admin-control|supervisor|router-watchdog|cert-renewer|swarm-cert-renewer|edge-control)"
    for script in ("confine.sh", "health.sh"):
        assert names in (ROOT / "scripts" / script).read_text(), script
