"""Remote control of edge routers, tested through the real parts: the real admin API over HTTPS (login, roles, audit, fleet jobs), a real gateway
zenohd with the real ACL and mTLS, edge zenohd routers (one reachable only through another edge) and the real EFDI-Edge edge_control.py,
one process per router, each in its own copy of the Edge tree. Opt-in like test_edge_fleet_e2e.py (EFDI_E2E=1, docker, openssl, git).

What is replaced, and only this: the scripts that would stop/start services, update the code or wipe the device (stop.sh, start.sh,
update.sh, self-destruct.sh in each copy just write down how they were called) and `sudo`/`reboot` (a fake first on PATH). Everything else
that edge_control does is the real code: verification, replay guard, config file edits, log reading, exec, detached update/OS-update runs and
their result files, the deploy ledger, the reboot and wipe timers, the clock guard, the intent pull loop.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error

import pytest

import test_edge_fleet_e2e as rig
from test_edge_fleet_e2e import EDGE, Fleet, PY, ROOT
from test_edge_intent_e2e import _call, _login, _have_pg, _put_intent, start_api

pytestmark = [rig.pytestmark, pytest.mark.skipif(shutil.which("git") is None, reason="git needed")]
PREFIX = "XX/UNIT"
E1, E2, E3, E4 = "SP-R1-edge", "SP-R2-edge", "SP-R3-edge", "SP-R4-edge"
TAG = "v1.2.3"
API_PORT, PG_PORT = 18444, 55442


def slot(name):
    return f"{PREFIX}/{name}"


MESH_READY_CONFIG = """{
  connect: { endpoints: ["tls/127.0.0.1:17480"] },
  access_control: {
    enabled: true,
    default_permission: "deny",
    rules: [
    ],
    subjects: [
    ],
    policies: [
    ],
  },
}
"""
STUB = '#!/usr/bin/env bash\necho "$(basename "$0") $*" >> "$EFDI_TEST_CALLS"\n{extra}exit 0\n'


def make_box(fl, name, intent_url=None, clock_future=False):
    """A private copy of the Edge tree for one router, with the dangerous scripts replaced by recorders, plus its edge-control process."""
    box = fl.d / f"box-{name}"
    shutil.copytree(EDGE, box, ignore=shutil.ignore_patterns(".git", "venv", ".venv", "state", "__pycache__", "*.bak*", "ansible", "draw.io", "docs", "tests", "examples"))
    for script, extra in (("stop.sh", ""), ("start.sh", ""), ("update.sh", "sleep 1\n"), ("self-destruct.sh", "")):
        path = box / "scripts" / script
        path.write_text(STUB.format(extra=extra))
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    fake = box / "fakebin"
    fake.mkdir()
    for tool in ("sudo", "reboot"):
        (fake / tool).write_text('#!/bin/sh\necho "' + tool + ' $*" >> "$EFDI_TEST_CALLS"\nexit 0\n')
        (fake / tool).chmod(0o755)
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], ["tag", TAG]):
        subprocess.run(["git", *args], cwd=box, check=True, capture_output=True)
    (box / "state" / "zenoh").mkdir(parents=True)
    certs = box / "certs"
    certs.mkdir()
    for src, dst in (("ca1.pem", "efdi-ca-root.pem"), (name + ".pem", name + "-cert.pem"), (name + "-key.pem", name + "-key.pem")):
        shutil.copy(fl.d / src, certs / dst)
    state = box / "state"
    (state / ".pids").mkdir(parents=True)
    (state / ".pids" / "presence.pid").write_text(str(os.getpid()))          # a service that is "running": the restart verification looks for it
    if clock_future:
        (state / "last-known-time").write_text(str(int(time.time()) + 30 * 86400))
    (box / "run.py").write_text(
        "import os, random, sys\nbox = os.path.dirname(os.path.abspath(__file__))\nsys.path[:0] = [box + '/transformer', box + '/transformer/control', box + '/compose', box + '/compose/control']\n"
        "import intent_pull\nintent_pull.BASE_S = 3\nrandom.uniform = lambda a, b: 1.0\nimport edge_control\nedge_control.main()\n")
    return box


def start_control(fl, name, box, local, intent_url=None, router=None):
    env = dict(os.environ, POD_STATE_DIR=str(box / "state"), PARTNER_NAMESPACE=name, DATA_NAMESPACE_PREFIX=PREFIX, EFDI_CERT_DIR=str(box / "certs"),
               ZENOH_LOCAL_ENDPOINT=f"tcp/127.0.0.1:{local}", PATH=f"{box / 'fakebin'}:{os.environ['PATH']}", EFDI_TEST_CALLS=str(box / "calls.log"),
               EDGE_INTENT_PULL="1" if intent_url else "0", GATEWAY_WEBUI_URL=intent_url or "", PYTHONUNBUFFERED="1", ROUTER_WATCHDOG_CONTAINER=router or "", ZENOH_LOCAL_TCP_PORT=str(local),
               PYTHONPATH=":".join(str(box / p) for p in ("transformer", "transformer/control", "compose", "compose/control")))
    env.pop("EFDI_E2E", None)
    log = open(fl.d / f"{name}-control.out", "w")
    proc = subprocess.Popen([PY, str(box / "run.py")], env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(box / "compose"))
    fl.procs.append(proc)
    return proc


def calls(box):
    path = box / "calls.log"
    return path.read_text().splitlines() if path.exists() else []


def until(check, timeout=30, every=0.5):
    end = time.time() + timeout
    value = None
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(every)
    return value


@pytest.fixture(scope="module")
def rc():
    if not _have_pg():
        pytest.skip("the pinned postgres image is not present")
    with tempfile.TemporaryDirectory() as tmp:
        fl = Fleet(tmp, [E1, E2, E3, E4], extra_certs=("gateway2", "g2-gateway", "evil-edge", "intruder"))
        fl.add_edge(E1, 10)
        fl.add_edge(E2, 11)
        fl.add_edge(E3, 12, via=17510)          # E3 has no link to the gateway: only to E1's router
        fl.add_edge(E4, 13)
        boxes = {}
        try:
            with start_api(fl, API_PORT, PG_PORT) as st:
                for idx, name in ((10, E1), (11, E2), (12, E3), (13, E4)):
                    boxes[name] = make_box(fl, name, clock_future=(name == E4))
                    (boxes[name] / "state" / "zenoh" / "config.json5").write_text(MESH_READY_CONFIG)       # the layout the mesh patch edits (as the Edge template has it)
                    start_control(fl, name, boxes[name], 17500 + idx, intent_url=st["base"] if name == E1 else None, router=fl.edges[name]["container"])
                time.sleep(4)
                st["boxes"] = boxes
                st["token"] = _login(st)
                yield st
        finally:
            fl.close()


def send(st, name, action, args=None, token=None, target=None):
    """POST /api/edge-control/send as the WebUI does; (http status, body)."""
    try:
        body = _call(st, "POST", "/api/edge-control/send", {"target": target or slot(name), "action": action, "args": args or {}}, token or st["token"])
        return 200, body
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def worked(response):
    """True only for an HTTP 200 whose answer says ok: a refusal at the API (400) or by the router both count as not worked."""
    return response[0] == 200 and response[1].get("ok") is True


def status(st, name):
    code, body = send(st, name, "status")
    assert code == 200, body
    return body


# ------------------------------------------------------------------ the WebUI path: login, role, audit

def test_the_webui_send_needs_a_login_and_a_superadmin(rc):
    import urllib.request
    request = urllib.request.Request(rc["base"] + "/api/edge-control/send", data=json.dumps({"target": slot(E1), "action": "status", "args": {}}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with pytest.raises(urllib.error.HTTPError) as info:
        urllib.request.urlopen(request, timeout=10, context=rc["ctx"])
    assert info.value.code in (401, 403)
    _call(rc, "POST", "/api/admin-users", {"username": "viewer1", "password": "viewer-pass-12345", "role": "admin"}, rc["token"])
    viewer = _call(rc, "POST", "/auth/login", {"username": "viewer1", "password": "viewer-pass-12345"})["access_token"]
    code, _ = send(rc, E1, "status", token=viewer)
    assert code == 403


def test_status_reports_what_the_gateway_needs_to_judge_a_router(rc):
    answer = status(rc, E1)
    assert answer["ok"] is True and answer["version"] == TAG and answer["clock"]["ok"] is True
    for key in ("running", "config", "deploy_history", "traffic", "intent", "uptime_s", "disk_free_mb", "cert_not_after", "os", "last_update", "last_os_update"):
        assert key in answer, key
    assert "presence" in answer["running"]


def test_bad_input_is_refused_before_it_is_sent(rc):
    assert send(rc, E1, "status", target="../etc")[0] == 400
    assert send(rc, E1, "update", {"to": "-rf"})[0] == 400
    assert send(rc, E1, "no_such_action")[0] == 400


def test_every_command_is_in_the_audit_log(rc):
    rows = _call(rc, "GET", "/api/audit-log", None, rc["token"])
    text = json.dumps(rows)
    assert "edge_command_sent" in text and "edge_command_answered" in text


# ------------------------------------------------------------------ the commands

def test_config_changes_the_env_file_and_refuses_the_keys_that_decide_who_may_command(rc):
    box = rc["boxes"][E2]
    code, answer = send(rc, E2, "config", {"set": {"EDGE_BUFFER_SAMPLES": 1234}})
    assert code == 200 and answer["ok"] is True, answer
    assert "EDGE_BUFFER_SAMPLES=1234" in (box / "compose" / ".env").read_text()
    assert status(rc, E2)["config"].get("EDGE_BUFFER_SAMPLES") == "1234"
    code, answer = send(rc, E2, "config", {"set": {"EDGE_CONTROL_SIGNERS": "evil"}})
    assert answer["ok"] is False and "EDGE_CONTROL_SIGNERS" in json.dumps(answer)
    code, answer = send(rc, E2, "config", {"set": {"EDGE_BUFFER_SAMPLES": 999999999}})
    assert answer["ok"] is False
    assert "EDGE_CONTROL_SIGNERS" not in (box / "compose" / ".env").read_text() and "EDGE_BUFFER_SAMPLES=1234" in (box / "compose" / ".env").read_text()


def test_logs_returns_the_tail_of_a_service_log_and_says_when_there_is_none(rc):
    logs = rc["boxes"][E2] / "state" / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "presence.log").write_text("".join(f"line {i}\n" for i in range(300)))
    code, answer = send(rc, E2, "logs", {"service": "presence", "lines": 5})
    assert answer["ok"] and answer["log"].splitlines() == [f"line {i}" for i in range(295, 300)]
    assert not worked(send(rc, E2, "logs", {"service": "nothing-here"}))
    assert not worked(send(rc, E2, "logs", {"service": "../../etc/passwd"}))


def test_exec_runs_a_command_and_a_failing_or_hanging_one_is_still_an_answer(rc):
    ok = send(rc, E2, "exec", {"argv": ["echo", "hello"]})[1]
    assert ok["ok"] and ok["stdout"].strip() == "hello" and ok["rc"] == 0
    assert send(rc, E2, "exec", {"shell": "echo err >&2; exit 3"})[1]["rc"] == 3
    assert not worked(send(rc, E2, "exec", {"argv": ["/no/such/binary"]}))
    slow = send(rc, E2, "exec", {"shell": "sleep 30", "timeout_s": 2})[1]
    assert slow["ok"] is False and "timed out" in slow["error"]
    assert not worked(send(rc, E2, "exec", {"argv": ["echo"], "shell": "echo"}))


def test_restart_stops_then_starts_with_the_remembered_selection_and_refuses_other_services(rc):
    box = rc["boxes"][E2]
    answer = send(rc, E2, "restart", {"service": "presence"})[1]
    assert answer["ok"] is True, answer
    got = calls(box)
    assert got.index("stop.sh presence") < got.index("start.sh --restore")
    assert not worked(send(rc, E2, "restart", {"service": "sshd"}))


def test_update_runs_detached_leaves_a_result_and_a_ledger_and_refuses_a_bad_tag(rc):
    box = rc["boxes"][E2]
    answer = send(rc, E2, "update", {"to": TAG})[1]
    assert answer["ok"] and answer["started"] is True
    done = until(lambda: (status(rc, E2)["last_update"] or {}).get("state") == "done")
    assert done, status(rc, E2)["last_update"]
    last = status(rc, E2)["last_update"]
    assert last["rc"] == 0 and last["to"] == TAG
    assert f"update.sh --to {TAG} --yes" in calls(box)
    ledger = [json.loads(line) for line in (box / "state" / "deploy-history.jsonl").read_text().splitlines()]
    assert [r["state"] for r in ledger if r["action"] == "update"] == ["pending", "done"]
    send(rc, E2, "update", {"rollback": True})
    assert until(lambda: "update.sh --rollback --yes" in calls(box))
    assert send(rc, E2, "update", {"to": "v1; rm -rf"})[0] == 400


def test_os_update_runs_the_os_only_path_and_records_it(rc):
    box = rc["boxes"][E2]
    assert send(rc, E2, "os_update")[1]["started"] is True
    assert until(lambda: (status(rc, E2)["last_os_update"] or {}).get("state") == "done")
    assert "update.sh --os-only --yes" in calls(box)


def test_reboot_goes_out_after_the_answer_and_a_container_restart_is_refused_outside_one(rc):
    box = rc["boxes"][E2]
    answer = send(rc, E2, "reboot")[1]
    assert answer["ok"] is True and "5 seconds" in answer["note"]
    assert not any(line.startswith(("sudo", "reboot")) for line in calls(box))      # not yet: the answer comes first
    assert until(lambda: "sudo -n reboot" in calls(box), timeout=15)                 # the fake sudo, not the real one
    if not os.path.exists("/.dockerenv"):
        assert not worked(send(rc, E2, "restart_pod"))


def test_self_destruct_needs_the_exact_hostname_confirmation_and_is_never_a_fleet_job(rc):
    box = rc["boxes"][E2]
    wrong = send(rc, E2, "self_destruct", {"confirm": "WIPE somewhere-else"})[1]
    assert wrong["ok"] is False and wrong["hostname"]
    assert not any(line.startswith("self-destruct.sh") for line in calls(box))
    right = send(rc, E2, "self_destruct", {"confirm": "WIPE " + wrong["hostname"]})[1]
    assert right["ok"] is True and right["started"] is True
    assert until(lambda: f"self-destruct.sh --execute --confirm WIPE {wrong['hostname']}" in calls(box), timeout=15)
    job = _call_raw(rc, "POST", "/api/fleet/jobs", {"action": "self_destruct", "args": {"confirm": "x"}, "targets": [slot(E2)], "confirm": 1})
    assert job[0] == 400


def _call_raw(st, method, path, body):
    try:
        return 200, _call(st, method, path, body, st["token"])
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


# ------------------------------------------------------------------ who may command, replay, a new gateway

def ident(d, cert):
    """(private key, certificate) bytes of a rig identity; the gateway's own is the rig's `server` leaf (CN gateway1)."""
    stem = "server" if cert == "gateway1" else cert
    return (d / f"{stem}-key.pem").read_bytes(), (d / f"{stem}.pem").read_bytes()


def _raw(fl, target, action, args, cert="gateway1", counter=None, envelope_out=None):
    """Sign with `cert` and publish on the gateway's local router, wait for the answer: (answer or None)."""
    sys.path.insert(0, str(ROOT / "compose/zenoh-admin"))
    from api.signed_command import sign
    d = fl.d
    counter = counter or int(time.time() * 1000)
    payload = {"action": action, "args": args, "target": target, "issued_at": time.time(), "counter": counter}
    envelope = sign(payload, *ident(d, cert))
    if envelope_out is not None:
        envelope_out.append(envelope)
    session = fl.local_session()
    got = []
    sub = session.declare_subscriber(f"{target}/ctl/status", lambda s: got.append(json.loads(s.payload.to_bytes())))
    time.sleep(0.5)
    session.put(f"{target}/ctl/cmd", json.dumps(envelope).encode())
    until(lambda: got, timeout=15)
    sub.undeclare()
    session.close()
    return got[0] if got else None


def test_a_replayed_command_is_refused(rc):
    first = _raw(rc["fl"], slot(E2), "status", {})
    assert first and first["ok"]
    again = _raw(rc["fl"], slot(E2), "status", {}, counter=first["counter"])
    assert again is not None and "refused" in again


def test_a_stale_command_is_refused(rc):
    from api.signed_command import sign
    d = rc["fl"].d
    payload = {"action": "status", "args": {}, "target": slot(E2), "issued_at": time.time() - 3600, "counter": int(time.time() * 1000) + 10}
    envelope = sign(payload, *ident(d, "gateway1"))
    session = rc["fl"].local_session()
    got = []
    sub = session.declare_subscriber(f"{slot(E2)}/ctl/status", lambda s: got.append(json.loads(s.payload.to_bytes())))
    time.sleep(0.5)
    session.put(f"{slot(E2)}/ctl/cmd", json.dumps(envelope).encode())
    until(lambda: got, timeout=10)
    sub.undeclare()
    session.close()
    assert got and "refused" in got[0]


def test_a_command_addressed_to_another_router_is_refused_by_this_one(rc):
    answer = _raw(rc["fl"], slot(E2), "status", {})
    assert answer and answer["ok"]
    # signed for E1, published on E2's key: the target inside does not match
    from api.signed_command import sign
    d = rc["fl"].d
    payload = {"action": "status", "args": {}, "target": slot(E1), "issued_at": time.time(), "counter": int(time.time() * 1000) + 20}
    envelope = sign(payload, *ident(d, "gateway1"))
    session = rc["fl"].local_session()
    got = []
    sub = session.declare_subscriber(f"{slot(E2)}/ctl/status", lambda s: got.append(json.loads(s.payload.to_bytes())))
    time.sleep(0.5)
    session.put(f"{slot(E2)}/ctl/cmd", json.dumps(envelope).encode())
    until(lambda: got, timeout=10)
    sub.undeclare()
    session.close()
    assert got and "refused" in got[0]


def test_another_gateway_certificate_name_is_obeyed_but_an_edge_name_is_not(rc):
    answer = _raw(rc["fl"], slot(E2), "status", {}, cert="gateway2")
    assert answer and answer["ok"] is True                         # no lock-out after the old gateway is lost
    for name in ("evil-edge", "g2-gateway"):                 # since 2026-12-14 only ^gateway[0-9]+$ is a gateway name
        refused = _raw(rc["fl"], slot(E2), "status", {}, cert=name)
        assert refused is not None and "refused" in refused, name


# ------------------------------------------------------------------ reaching a router with no link to the gateway

def test_an_edge_with_no_link_to_the_gateway_is_reached_and_answers_through_its_neighbour(rc):
    code, answer = send(rc, E3, "status")
    assert code == 200 and answer["ok"] is True, answer
    code, answer = send(rc, E3, "exec", {"argv": ["echo", "via-e1"]})
    assert code == 200 and answer["stdout"].strip() == "via-e1"


# ------------------------------------------------------------------ the clock guard

def test_a_router_whose_clock_is_behind_what_it_remembered_says_so(rc):
    answer = status(rc, E4)
    assert answer["clock"]["ok"] is False and answer["clock"].get("behind_s", 0) > 86400


# ------------------------------------------------------------------ fleet jobs

def wait_job(st, job_id, timeout=240):
    def done():
        job = _call(st, "GET", f"/api/fleet/jobs/{job_id}", None, st["token"])
        return job if job["status"] != "running" else None
    return until(done, timeout=timeout, every=2)


def test_a_status_job_over_several_routers_finishes_with_every_answer(rc):
    code, job = _call_raw(rc, "POST", "/api/fleet/jobs", {"action": "status", "targets": [slot(E1), slot(E2), slot(E3)], "batch_size": 2})
    assert code == 200, job
    done = wait_job(rc, job["id"])
    assert done and done["status"] == "done", done
    assert done["counts"].get("ok") == 3, done["counts"]


def test_a_restart_job_needs_the_confirmation_count_and_is_verified_with_status(rc):
    body = {"action": "restart", "args": {"service": "presence"}, "targets": [slot(E1), slot(E2)], "batch_size": 1}
    assert _call_raw(rc, "POST", "/api/fleet/jobs", body)[0] == 400                      # no confirm: refused
    code, job = _call_raw(rc, "POST", "/api/fleet/jobs", {**body, "confirm": 2})
    assert code == 200, job
    done = wait_job(rc, job["id"])
    assert done and done["status"] == "done" and done["counts"].get("ok") == 2, done
    for name in (E1, E2):
        assert "stop.sh presence" in calls(rc["boxes"][name])


def test_an_update_job_is_confirmed_by_the_version_the_router_reports(rc):
    code, job = _call_raw(rc, "POST", "/api/fleet/jobs", {"action": "update", "args": {"to": TAG}, "targets": [slot(E1)], "batch_size": 1, "confirm": 1})
    assert code == 200, job
    done = wait_job(rc, job["id"], timeout=300)
    assert done and done["counts"].get("ok") == 1, done
    wrong = _call_raw(rc, "POST", "/api/fleet/jobs", {"action": "update", "args": {"to": "v9.9.9"}, "targets": [slot(E1)], "batch_size": 1, "confirm": 1})[1]
    done = wait_job(rc, wrong["id"], timeout=300)
    assert done and done["counts"].get("failed", 0) == 1, done                            # it ran, but the router still reports v1.2.3: not confirmed


def test_a_router_that_never_answers_fails_the_job_and_the_failure_limit_stops_it(rc):
    ghost = slot("SP-GHOST-edge")
    code, job = _call_raw(rc, "POST", "/api/fleet/jobs", {"action": "status", "targets": [ghost, slot(E1)], "batch_size": 1, "max_fail_pct": 0, "retries": 0, "retry_delay_s": 10})
    assert code == 200, job
    done = wait_job(rc, job["id"], timeout=200)
    assert done and done["counts"].get("offline", 0) + done["counts"].get("failed", 0) >= 1 and done["status"] in ("halted", "stopped", "failed", "done"), done


# ------------------------------------------------------------------ the intent loop on a real edge

def test_the_edge_pulls_the_gateways_settings_by_itself_and_reports_the_version(rc):
    box = rc["boxes"][E1]
    put = _put_intent(rc, {"settings": {"EDGE_BUFFER_SAMPLES": "777"}, "release": None, "canaries": []}, rc["token"])
    def applied():
        try:                                                  # the edge is busy while it patches its router config and restarts the router
            return (status(rc, E1)["intent"] or {}).get("version") == put["version"]
        except Exception:
            return False
    ok = until(applied, timeout=150, every=3)
    assert ok, (rc["d"] / f"{E1}-control.out").read_text()[-1500:]
    assert "EDGE_BUFFER_SAMPLES=777" in (box / "compose" / ".env").read_text()
    answer = until(lambda: status(rc, E1) if True else None, timeout=120, every=3)
    assert (answer["intent"] or {}).get("error") is None, answer["intent"]


def test_a_release_is_offered_to_the_canary_first_and_not_to_the_rest(rc):
    from test_edge_intent_e2e import _fetch
    sys.path.insert(0, str(EDGE / "compose/control"))
    import signed_command
    _put_intent(rc, {"settings": {}, "release": "v9.9.9", "canaries": [slot(E2)]}, rc["token"])
    root = (rc["d"] / "ca1.pem").read_bytes()
    canary = signed_command.verify(_fetch(rc, E2), root_pem=root, signers={"gateway1"}, target=E2, last_counter=0)
    other = signed_command.verify(_fetch(rc, E3), root_pem=root, signers={"gateway1"}, target=E3, last_counter=0)
    assert canary["release"] == "v9.9.9" and other["release"] is None
    _put_intent(rc, {"settings": {}, "release": None, "canaries": []}, rc["token"])
