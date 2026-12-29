"""The WebUI list of TAK servers: the API (api/tak_servers.py) and the host control agent that turns each row into its own
processes (admin_control._reconcile_endpoints)."""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="endpoint-lists-")
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

import asyncio  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "compose" / "control"))

from api import tak_package, tak_servers as api  # noqa: E402
import admin_control  # noqa: E402

ACTOR = SimpleNamespace(id="u1")


def run(coro):
    return asyncio.run(coro)


def route(method, path):
    return next(r.endpoint for r in api.router.routes if r.path == api.router.prefix + path and method in r.methods)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """Folders of this file. Set on the modules: another test file may have loaded them before, with the folders of a gateway."""
    monkeypatch.setattr(api, "LIST", Path(_TMP, "zenoh", "tak-servers.json"))
    for module in (api, tak_package):
        monkeypatch.setattr(module, "_PACKAGE_DIR", os.path.join(_TMP, "tak"))
    api.LIST.unlink(missing_ok=True)


def call(method, path, *args, **kw):
    with patch.object(api, "write_audit", AsyncMock()), patch.object(api, "_control_async", AsyncMock(return_value={})) as ctl:
        out = run(route(method, path)(*args, db=None, actor=ACTOR, **kw))
    return out, ctl


def test_rows_are_saved_privately_and_reconciled():
    out, ctl = call("POST", "", api.TakIn(name="Lab-1", host="192.0.2.6"))
    assert out["name"] == "lab-1" and out["port"] == 8089 and out["tls"] is True
    assert api.LIST.stat().st_mode & 0o037 == 0   # owner rw, group read (the service user), nobody else
    assert json.loads(api.LIST.read_text())["rows"][0]["host"] == "192.0.2.6"
    ctl.assert_awaited_with("/v1/endpoints/tak/reconcile", method="POST", timeout=30)
    with pytest.raises(HTTPException) as exc:
        call("POST", "", api.TakIn(name="lab-1", host="192.0.2.50"))
    assert exc.value.status_code == 409


def test_bad_addresses_are_refused():
    for host in ("http://192.0.2.5", "192.0.2.5:8089", "a b", ""):
        with pytest.raises(ValidationError):
            api.TakIn(name="x", host=host)
    with pytest.raises(ValidationError):
        api.TakIn(name="-x", host="192.0.2.5")
    assert api.TakIn(name="x", host="tak-3.example.org").host == "tak-3.example.org"


def test_update_and_delete():
    call("POST", "", api.TakIn(name="a1", host="192.0.2.50", host_fallback="192.0.2.51"))
    out, _ = call("PUT", "/{name}", "a1", api.TakUpdate(port=8087, enabled=False, host_fallback=""))
    assert out["port"] == 8087 and out["enabled"] is False and out["host"] == "192.0.2.50" and out["host_fallback"] is None
    call("DELETE", "/{name}", "a1")
    assert api.read_rows() == []
    with pytest.raises(HTTPException):
        call("DELETE", "/{name}", "a1")


def test_an_aartos_is_read_by_an_edge_router_and_never_from_here():
    """The gateway has no direct AARTOS connection: no list, no service, no program."""
    assert set(admin_control.ENDPOINT_MANIFESTS) == {"tak", "sitaware-egress"}
    assert not [name for name in admin_control.SERVICE_NAMES if "aartos" in name]
    assert not list((ROOT / "compose" / "bridges").rglob("aartos*.py"))


def test_rows_hide_certificate_paths():
    call("POST", "", api.TakIn(name="tak-hq", host="tak.example.org", host_fallback="192.0.2.141"))
    with patch.object(api, "store_package", AsyncMock(return_value={"cert": "/x/cert.pem", "key": "/x/key.pem", "ca": "/x/ca.pem"})):
        out, _ = call("POST", "/{name}/certificate", "tak-hq", None, None, None, None)
    assert out["has_certificate"] is True and "key" not in out
    assert api.read_rows()[0]["key"] == "/x/key.pem"
    with patch.object(api, "_control_async", AsyncMock(return_value={"tak-hq": {"out": {"running": True}}})):
        rows = run(route("GET", "")(_=None))
    assert rows[0]["status"] == {"out": {"running": True}} and "cert" not in rows[0]


# --- the control agent: one process per row and role ---------------------------------------------------------------

def test_units_per_row():
    row = {"name": "hq", "host": "tak.example.org", "host_fallback": "192.0.2.141", "port": 8089, "receive": True,
           "cert": "/c", "key": "/k", "ca": "/a"}
    units = admin_control._endpoint_units("tak", row)
    assert [u[0] for u in units] == ["out", "in", "alerts"]
    assert units[0][1][2:] == ["--direction", "out", "--host", "tak.example.org", "--host", "192.0.2.141", "--port", "8089",
                               "--tls", "--cert", "/c", "--key", "/k", "--ca", "/a"]
    assert "TAK_FEED_ID" not in units[0][2]                     # the lease stays keyed on the server's TLS fingerprint
    assert units[0][2]["TAK_TRAIL_STATE"].endswith("tak-trails-hq.json") and units[0][2]["TAK_TLS"] == "1"
    assert units[0][2]["TAK_ROW"] == "hq"                         # its own stats files: rows run one script, files overwrite
    plain = admin_control._endpoint_units("tak", {"name": "lab", "host": "192.0.2.141", "port": 8087, "tls": False})
    assert "--tls" not in plain[0][1] and plain[0][2]["TAK_TLS"] == plain[0][2]["TAK_INGEST_TLS"] == "0"
    with patch.dict(os.environ, {"TAK_CERT": "", "TAK_KEY": "", "TAK_CA": ""}):
        with pytest.raises(ValueError):
            admin_control._endpoint_units("tak", {"name": "hq", "host": "tak.example.org"})


def test_reconcile_starts_keeps_and_stops_processes(tmp_path, monkeypatch):
    script = tmp_path / "fake_bridge.py"
    script.write_text("import time\nwhile True: time.sleep(1)\n")
    manifest = tmp_path / "tak-servers.json"
    monkeypatch.setattr(admin_control, "PID_DIR", tmp_path / "pids")
    monkeypatch.setattr(admin_control, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(admin_control, "ENDPOINT_MANIFESTS", {"tak": manifest})
    monkeypatch.setattr(admin_control, "_TAK_BRIDGE_SCRIPT", script)
    monkeypatch.setattr(admin_control, "_SITAWARE_VENV_PYTHON", Path(sys.executable))
    monkeypatch.setattr(admin_control, "ROOT", tmp_path)
    starter = tmp_path / "confine.sh"      # the real one gives a service an empty /tmp, where this script lies (tests/test_confine.py)
    starter.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    starter.chmod(0o755)
    monkeypatch.setattr(admin_control, "_CONFINE", starter)
    (tmp_path / "compose").mkdir()
    rows = [{"name": name, "host": "192.0.2.50", "port": 8087, "tls": False, "alerts": False, "enabled": name != "off"} for name in ("a1", "a2", "off")]
    manifest.write_text(json.dumps({"rows": rows}))
    try:
        first = admin_control._reconcile_endpoints("tak")
        assert sorted(first["started"]) == ["ep-tak-a1-out", "ep-tak-a2-out"]
        time.sleep(0.2)
        status = admin_control._endpoint_statuses("tak")
        assert status["a1"]["out"]["running"] and not status["off"]["out"]["running"]
        assert sorted(admin_control._reconcile_endpoints("tak")["unchanged"]) == ["ep-tak-a1-out", "ep-tak-a2-out"]
        rows[1]["port"] = 8088                                  # a changed row is restarted
        manifest.write_text(json.dumps({"rows": rows[:2]}))
        assert admin_control._reconcile_endpoints("tak")["started"] == ["ep-tak-a2-out"]
        manifest.write_text(json.dumps({"rows": rows[:1]}))      # a removed row is stopped
        assert admin_control._reconcile_endpoints("tak")["stopped"] == ["ep-tak-a2-out"]
    finally:
        manifest.write_text(json.dumps({"rows": []}))
        admin_control._reconcile_endpoints("tak")


def _load(name, rel):
    import importlib.util
    for sub in ("compose", "compose/control", "compose/bridges", "compose/layers/vendors/tak"):
        if str(ROOT / sub) not in sys.path:
            sys.path.insert(0, str(ROOT / sub))
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("tls", [True, False])
def test_every_unit_argv_is_accepted_by_its_script(tls):
    """A flag one of the three scripts does not take would crash-loop that row every 60 s."""
    bridge = _load("tak_bridge_argv", "compose/bridges/vendors/tak/tak_bridge.py")
    alerts = _load("tak_alert_layer_argv", "compose/layers/vendors/tak/tak_alert_layer.py")
    row = {"name": "hq", "host": "tak.example.org", "host_fallback": "192.0.2.141", "port": 8089, "tls": tls,
           "server_name": "takserver", "receive": True, "alerts": True, "cert": "/c", "key": "/k", "ca": "/a"}
    seen = {}
    with patch.object(bridge, "run_out", lambda a: seen.__setitem__("out", a)), \
            patch.object(bridge, "run", lambda a: seen.__setitem__("in", a)), \
            patch.object(alerts, "run", lambda a: seen.__setitem__("alerts", a)):
        for role, argv, env in admin_control._endpoint_units("tak", row):
            with patch.dict(os.environ, env):
                (alerts.main if role == "alerts" else bridge.main)(argv[2:])
            assert seen[role].tls is tls and seen[role].host == ["tak.example.org", "192.0.2.141"], role
            assert seen[role].tls_server_name == ("takserver" if tls else None), role
    assert sorted(seen) == ["alerts", "in", "out"]


def test_supervisor_never_adopts_a_row_process(tmp_path, monkeypatch):
    """tak_layer runs the same script as the rows; a row's process must not be taken for it."""
    import subprocess
    import supervisor
    script = tmp_path / "compose" / "bridges" / "vendors" / "tak" / "tak_bridge.py"
    script.parent.mkdir(parents=True)
    script.write_text("import time\nwhile True: time.sleep(1)\n")
    monkeypatch.setattr(admin_control, "ROOT", tmp_path)
    monkeypatch.setattr(admin_control, "PID_DIR", tmp_path / "pids")
    (tmp_path / "pids").mkdir()
    process = subprocess.Popen([sys.executable, str(script), "--direction", "out"])
    try:
        time.sleep(0.3)
        assert process.pid in supervisor.orphan_pids("tak_layer")           # unclaimed: looks like a lost tak_layer
        (tmp_path / "pids" / "ep-tak-lab-1-out.pid").write_text(str(process.pid))
        assert process.pid not in supervisor.orphan_pids("tak_layer")       # claimed by its row: left alone
    finally:
        process.kill()


@pytest.fixture
def sitaware_feeds(tmp_path, monkeypatch):
    """The two files the console writes for the SitaWare feeds, and a script that only waits."""
    script = tmp_path / "sitaware_bridge.py"
    script.write_text("import time\nwhile True: time.sleep(1)\n")
    starter = tmp_path / "confine.sh"
    starter.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    starter.chmod(0o755)
    (tmp_path / "compose").mkdir()
    manifest, secrets = tmp_path / "targets.json", tmp_path / "secrets.json"
    for name, value in dict(PID_DIR=tmp_path / "pids", LOG_DIR=tmp_path / "logs", ROOT=tmp_path, _CONFINE=starter, _SITAWARE_VENV_PYTHON=Path(sys.executable),
                            _SITAWARE_LAYER_SCRIPT=script, SITAWARE_EGRESS_SECRET_PATH=secrets).items():
        monkeypatch.setattr(admin_control, name, value)
    monkeypatch.setattr(admin_control, "ENDPOINT_MANIFESTS", {"sitaware-egress": manifest})

    def write(rows, credentials=None):
        manifest.write_text(json.dumps(rows))
        secrets.write_text(json.dumps(credentials or {}))
        return admin_control._reconcile_endpoints("sitaware-egress")
    yield write
    write([])


def test_a_sitaware_feed_is_one_process_with_its_own_settings(sitaware_feeds, monkeypatch):
    monkeypatch.setenv("SITAWARE_HQ_NVG_PASS", "of-another-feed")
    rows = [{"id": "t1", "name": "HQ b", "port": 8090, "path": "/nvg/b"}, {"id": "t2", "name": "open", "port": 8091}, {"id": "t3", "name": "no port"},
            {"id": "off", "name": "off", "port": 8092, "enabled": False}, {"id": "../x", "name": "bad", "port": 1}, "junk"]
    done = sitaware_feeds(rows, {"t1": {"username": "u", "password": "p"}})
    assert sorted(done["started"]) == ["sitaware-egress-t1", "sitaware-egress-t2"] and done["blocked"] == [{"name": "no port", "reason": "no port configured"}]
    first, second = ({k: v for k, v in admin_control._endpoint_units("sitaware-egress", row)[0][2].items()} for row in rows[:2])
    assert (first["SITAWARE_HQ_NVG_BIND"], first["SITAWARE_HQ_NVG_PORT"], first["SITAWARE_HQ_NVG_PATH"]) == ("0.0.0.0", "8090", "/nvg/b")
    assert (first["SITAWARE_HQ_NVG_USER"], first["SITAWARE_HQ_NVG_PASS"], first["SITAWARE_LATENCY_NAME"]) == ("u", "p", "sitaware_layer-HQ b")
    assert (second["SITAWARE_HQ_NVG_USER"], second["SITAWARE_HQ_NVG_PASS"], second["SITAWARE_HQ_NVG_PATH"]) == ("", "", "/nvg")
    pid = int((admin_control.PID_DIR / "sitaware-egress-t1.pid").read_text())
    settings, until = Path(f"/proc/{pid}/environ"), time.monotonic() + 5
    while not settings.read_bytes() and time.monotonic() < until:      # empty while the program is being started
        time.sleep(0.01)
    assert settings.read_bytes().split(b"\0").count(b"SITAWARE_HQ_NVG_PASS=p") == 1


def test_a_sitaware_feed_that_died_or_changed_is_started_again_and_a_removed_one_stops(sitaware_feeds):
    row = {"id": "t1", "name": "hq", "port": 8090}
    sitaware_feeds([row])
    time.sleep(0.2)
    status = admin_control._endpoint_statuses("sitaware-egress")
    pid = status["t1"]["feed"]["pid"]
    assert status["t1"]["feed"]["running"] and sitaware_feeds([row])["unchanged"] == ["sitaware-egress-t1"]
    os.kill(pid, 9)
    os.waitpid(pid, 0)
    assert sitaware_feeds([row])["started"] == ["sitaware-egress-t1"]                            # the 60 s watch does this without anybody asking
    assert sitaware_feeds([row], {"t1": {"username": "u", "password": "new"}})["started"] == ["sitaware-egress-t1"]
    assert "new" not in (admin_control.PID_DIR / "sitaware-egress-t1.hash").read_text()
    assert sitaware_feeds([])["stopped"] == ["sitaware-egress-t1"]
