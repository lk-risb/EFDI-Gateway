"""A router fetches its fleet intent from the real admin API (uvicorn over HTTPS, a throwaway PostgreSQL, the real authorisation and signing):
the edge's own intent_pull.fetch signs with its certificate, the gateway answers a document signed with its identity, and the edge's
verify() accepts it. An unlisted router is refused, a revoked one is told to stop sending. Opt-in like test_edge_fleet_e2e.py (EFDI_E2E=1, docker, openssl)."""
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import pytest

import test_edge_fleet_e2e as rig
from test_edge_fleet_e2e import EDGE, Fleet, PY, ROOT

pytestmark = rig.pytestmark
PG_IMAGE = "postgres:18@sha256:4ef4dbc939d61acea57712655ddb4b4ab27419c913f94cca0cd57cb3ea3c2280"
PG_PORT, API_PORT = 55441, 18443
NAME = "SP-I-edge"


def _have_pg() -> bool:
    return subprocess.run(["docker", "image", "inspect", PG_IMAGE], capture_output=True).returncode == 0


import contextlib


@contextlib.contextmanager
def start_api(fl, api_port=API_PORT, pg_port=PG_PORT):
    """The real admin API (uvicorn over HTTPS on a throwaway PostgreSQL) for a running Fleet; yields what the tests need."""
    d = fl.d
    pg = f"e2e-pg-{os.getpid()}-{pg_port}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", pg, "-e", "POSTGRES_DB=admin", "-e", "POSTGRES_USER=t", "-e", "POSTGRES_PASSWORD=t",
                    "-p", f"127.0.0.1:{pg_port}:5432", PG_IMAGE], check=True, capture_output=True)
    for _ in range(40):
        if subprocess.run(["docker", "exec", pg, "pg_isready", "-U", "t", "-d", "admin"], capture_output=True).returncode == 0:
            break
        time.sleep(1)
    time.sleep(2)
    zc = d / "zc"
    (zc / "tls").mkdir(parents=True, exist_ok=True)
    shutil.copy(d / "gw.json5", zc / "config.json5")
    for src, dst in (("server.pem", "pod-cert.pem"), ("server-key.pem", "pod-key.pem")):
        shutil.copy(d / src, zc / "tls" / dst)
    certs = d / "gwcerts"
    certs.mkdir(exist_ok=True)
    shutil.copy(d / "ca1.pem", certs / "efdi-ca-root.pem")
    env = dict(os.environ, ZENOH_ADMIN_DB_ADDRESS=f"localhost:{pg_port}", ZENOH_ADMIN_DB_USER="t", ZENOH_ADMIN_DB_PASSWORD="t",
               ZENOH_ADMIN_SECRET_KEY="e2e-secret-key-" + "x" * 30, ZENOH_ADMIN_FIRST_USER="admin", ZENOH_ADMIN_FIRST_PASS="e2e-pass-12345",
               ZENOH_CONFIG_PATH=str(zc / "config.json5"), EFDI_CERT_DIR=str(certs), PARTNER_NAMESPACE="gateway1",
               POD_STATE_DIR=str(d / "gwstate"), PYTHONUNBUFFERED="1",
               PYTHONPATH=os.pathsep.join((str(ROOT / "transformer"), str(ROOT / "compose"))))      # the shared modules; the image copies them
    (d / "gwstate").mkdir(exist_ok=True)
    log = open(d / "api.out", "w")
    api = subprocess.Popen([PY, "-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", str(api_port), "--ssl-keyfile", str(d / "server-key.pem"),
                            "--ssl-certfile", str(d / "server.pem")], env=env, cwd=str(ROOT / "compose/zenoh-admin"), stdout=log, stderr=subprocess.STDOUT)
    ctx = ssl.create_default_context(cafile=str(d / "ca1.pem"))
    ok = False
    for _ in range(60):
        try:
            urllib.request.urlopen(f"https://127.0.0.1:{api_port}/auth/login", timeout=2, context=ctx)
        except urllib.error.HTTPError:
            ok = True
            break
        except Exception:
            time.sleep(1)
    try:
        assert ok, (d / "api.out").read_text()[-2000:]
        yield dict(fl=fl, d=d, ctx=ctx, base=f"https://127.0.0.1:{api_port}")
    finally:
        api.terminate()
        try:
            api.wait(10)
        except subprocess.TimeoutExpired:
            api.kill()
        subprocess.run(["docker", "rm", "-f", pg], capture_output=True)


@pytest.fixture(scope="module")
def stack():
    if not _have_pg():
        pytest.skip("the pinned postgres image is not present")
    with tempfile.TemporaryDirectory() as tmp:
        fl = Fleet(tmp, [NAME], extra_certs=("intruder-edge", "SP-R-edge"))
        try:
            with start_api(fl) as st:
                yield st
        finally:
            fl.close()


def _call(stack, method, path, body=None, token=None, headers=None):
    request = urllib.request.Request(stack["base"] + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                     headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {}), **(headers or {})})
    with urllib.request.urlopen(request, timeout=20, context=stack["ctx"]) as response:
        return json.loads(response.read())


def _put_intent(stack, body, token):
    version = _call(stack, "GET", "/api/fleet/intent", token=token)["loaded_version"]
    return _call(stack, "PUT", "/api/fleet/intent", body, token, {"X-Loaded-Version": version})


def _login(stack):
    return _call(stack, "POST", "/auth/login", {"username": "admin", "password": "e2e-pass-12345"})["access_token"]


def _fetch(stack, name):
    sys.path.insert(0, str(EDGE / "compose/control"))
    import intent_pull
    d = stack["d"]
    return intent_pull.fetch(stack["base"], str(d / "ca1.pem"), (d / f"{name}-key.pem").read_bytes(), (d / f"{name}.pem").read_bytes(), time.time())


def test_a_listed_router_gets_the_intent_signed_by_the_gateway_and_verifies_it(stack):
    token = _login(stack)
    put = _put_intent(stack, {"settings": {"EDGE_BUFFER_SAMPLES": "4000"}, "release": None, "canaries": []}, token)
    assert put["version"] >= 1
    sys.path.insert(0, str(EDGE / "compose/control"))
    import signed_command
    envelope = _fetch(stack, NAME)
    out = signed_command.verify(envelope, root_pem=(stack["d"] / "ca1.pem").read_bytes(), signers={"gateway1"}, target=NAME, last_counter=0)
    assert out["settings"] == {"EDGE_BUFFER_SAMPLES": "4000"} and out["version"] == put["version"] and out["target"] == NAME


def test_a_router_that_is_not_on_the_list_is_refused(stack):
    with pytest.raises(urllib.error.HTTPError) as info:
        _fetch(stack, "intruder-edge")
    assert info.value.code == 403


def test_a_revoked_router_is_told_to_stop_and_revoked_is_final(stack):
    token = _login(stack)
    _fetch(stack, NAME)                                              # listed and fine first
    _call(stack, "POST", "/api/fleet/registry", {"names": [NAME]}, token)
    _call(stack, "PUT", "/api/fleet/registry/" + NAME, {"state": "revoked", "note": "e2e revoke"}, token)
    sys.path.insert(0, str(EDGE / "compose/control"))
    import intent_pull
    import signed_command
    order = signed_command.verify(_fetch(stack, NAME), root_pem=(stack["d"] / "ca1.pem").read_bytes(), signers={"gateway1"}, target=NAME, last_counter=0)
    held = []
    assert "removed" in intent_pull.apply_payload(order, {}, {"hold": lambda: held.append(1)}, time.time())["error"] and held == [1]
    assert "settings" not in order and "gateways" not in order
    with pytest.raises(urllib.error.HTTPError) as again:             # revoked is final: it cannot be moved back
        _call(stack, "PUT", "/api/fleet/registry/" + NAME, {"state": "enrolled", "note": "back"}, token)
    assert again.value.code == 409
