"""The whole control path over the real thing: the gateway's own signer (api/edge_control.send_signed) -> gateway zenohd (real ACL, mTLS) ->
edge zenohd -> the real EFDI-Edge edge_control.py -> its answer back up. Opt-in like test_edge_fleet_e2e.py (EFDI_E2E=1, docker, openssl)."""
import asyncio
import os
import subprocess
import tempfile
import time

import pytest

import test_edge_fleet_e2e as rig
from test_edge_fleet_e2e import EDGE, Fleet, PY

pytestmark = rig.pytestmark
NAME = "SP-C-edge"
SLOT = "XX/UNIT/" + NAME


@pytest.fixture(scope="module")
def chain():
    with tempfile.TemporaryDirectory() as tmp:
        fl = Fleet(tmp, [NAME])
        e = fl.add_edge(NAME, 5)
        certs = fl.d / "edge-certs"
        certs.mkdir()
        for src, dst in (("ca1.pem", "efdi-ca-root.pem"), (NAME + ".pem", NAME + "-cert.pem"), (NAME + "-key.pem", NAME + "-key.pem")):
            (certs / dst).write_bytes((fl.d / src).read_bytes())
        env = dict(os.environ, POD_STATE_DIR=str(e["state"]), PARTNER_NAMESPACE=NAME, DATA_NAMESPACE_PREFIX="XX/UNIT", EFDI_CERT_DIR=str(certs),
                   ZENOH_LOCAL_ENDPOINT=f"tcp/127.0.0.1:{e['local']}", EDGE_INTENT_PULL="0", PYTHONUNBUFFERED="1",
                   PYTHONPATH=":".join(str(EDGE / p) for p in ("transformer", "transformer/control", "compose", "compose/control")))
        log = open(fl.d / "edge-control.out", "w")
        p = subprocess.Popen([PY, str(EDGE / "compose/control/edge_control.py")], env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(EDGE / "compose"))
        fl.procs.append(p)
        time.sleep(3)
        try:
            yield fl
        finally:
            fl.close()


def _send(fl, monkeypatch, target, action, args=None):
    from api import edge_control as ec
    monkeypatch.setattr(ec, "_ROUTER_TLS_DIR", str(fl.d / "tls"))
    monkeypatch.setattr(ec, "_OWN_CERT_DIR", str(fl.d / "none"))
    monkeypatch.setattr(ec, "open_local_session", fl.local_session)
    return asyncio.run(ec.send_signed(target, action, args or {}))


def test_the_gateway_status_command_reaches_the_real_edge_control_and_is_answered(chain, monkeypatch):
    answer = _send(chain, monkeypatch, SLOT, "status")
    assert answer is not None, (chain.d / "edge-control.out").read_text()
    assert answer.get("ok") is True and "version" in answer


def test_a_command_signed_by_an_unlisted_name_is_refused(chain, monkeypatch):
    # sign with the intruder certificate instead of the gateway's: the edge must not obey it
    import shutil
    d = chain.d / "tls-intruder"
    d.mkdir(exist_ok=True)
    shutil.copy(chain.d / "intruder.pem", d / "pod-cert.pem")
    shutil.copy(chain.d / "intruder-key.pem", d / "pod-key.pem")
    from api import edge_control as ec
    monkeypatch.setattr(ec, "_ROUTER_TLS_DIR", str(d))
    monkeypatch.setattr(ec, "_OWN_CERT_DIR", str(chain.d / "none"))
    monkeypatch.setattr(ec, "open_local_session", chain.local_session)
    answer = asyncio.run(ec.send_signed(SLOT, "status", {}))
    assert answer is None or answer.get("ok") is False or "refused" in answer
