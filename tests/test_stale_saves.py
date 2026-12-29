"""A page loaded before somebody else's change must not write the old values back (api/save_guard.py).

Every page that sends a whole document sends back the version it was filled from; the server refuses one that is not the live version any more."""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from test_managed_router import configure_state_paths, fields  # noqa: E402

from api import access_tools, config, deps, fleet_intent, fleet_inventory, gateway_sync, release_rules, release_signers, router_apply, router_config  # noqa: E402
from api.db import get_db  # noqa: E402

HEADER = "X-Loaded-Version"
SIGNER = 'a@example namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAABAgMEBQYHCAkKCwwNDg8QERITFBUWFxgZGhscHR4f'


@pytest.fixture
def console(monkeypatch, tmp_path):
    """The real routes, saving into a temporary folder. Only the database, the login and the restart of the router are stand-ins."""
    current = configure_state_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    current.write_text(router_config.render(fields()))
    monkeypatch.setattr(router_apply, "restart_router_container", lambda: (True, None))
    monkeypatch.setattr(router_apply, "wait_for_router_health", lambda: True)
    monkeypatch.setattr(release_rules, "_DIR", tmp_path)
    monkeypatch.setattr(release_signers, "SIGNERS_PATH", tmp_path / "signers")
    monkeypatch.setattr(release_signers, "WANTED_PATH", tmp_path / "wanted")
    monkeypatch.setattr(gateway_sync, "STATE_PATH", tmp_path / "gateway-sync.json")
    monkeypatch.setattr(fleet_inventory, "ask_now", lambda: None)
    intent = {"version": 1, "settings": {}, "release": None, "canaries": [], "wave_pct": 10, "min_confirm_pct": 50, "state": "none", "note": ""}

    async def nothing(*args, **kwargs):
        return SimpleNamespace(id=1)

    async def load_intent(db):
        return dict(intent)

    async def save_intent(db, new):
        intent.update(new)
    for module in (access_tools, config, fleet_intent, gateway_sync, release_rules, release_signers):
        monkeypatch.setattr(module, "write_audit", nothing)
    monkeypatch.setattr(config, "create_revision", nothing)
    monkeypatch.setattr(config, "set_revision_state", nothing)
    monkeypatch.setattr(fleet_intent, "load_intent", load_intent)
    monkeypatch.setattr(fleet_intent, "save_intent", save_intent)

    app = FastAPI()
    app.middleware("http")(gateway_sync.guard_writes)
    for module in (access_tools, config, fleet_intent, gateway_sync, release_rules, release_signers):
        app.include_router(module.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace()
    app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(id="u1", role="superadmin", username="root", is_active=True)
    client = TestClient(app)
    client.intent = intent
    return client


def _config_with(**changes):
    return lambda answer: {**answer["fields"], **changes}


# what a page reads, where it saves, and two different changes of it
SAVES = [
    ("/api/config", "/api/config", _config_with(edge_routers=["XX/CMD/a-edge"], trusted_peers=["p1"]),
     _config_with(edge_routers=["XX/CMD/b-edge"], trusted_peers=["p1"])),
    ("/api/config/rendered", "/api/config/rendered", lambda a: {"rendered": a["rendered"] + "\n// one\n"}, lambda a: {"rendered": a["rendered"] + "\n// two\n"}),
    ("/api/release-rules", "/api/release-rules", lambda a: {"rules": a["rules"] + [{"source": "one", "to": []}]},
     lambda a: {"rules": a["rules"] + [{"source": "two", "to": []}]}),
    ("/api/fleet/signers", "/api/fleet/signers", lambda a: {"signers": a["signers"] + SIGNER + "\n"},
     lambda a: {"signers": a["signers"] + SIGNER.replace("a@", "b@") + "\n"}),
    ("/api/gateway-sync", "/api/gateway-sync/members", lambda a: {"members": a["members"] + [{"name": "one", "url": "https://one"}], "join": False},
     lambda a: {"members": a["members"] + [{"name": "two", "url": "https://two"}], "join": False}),
    ("/api/fleet/intent", "/api/fleet/intent", lambda a: {"settings": {**a["settings"], "ONE": "1"}}, lambda a: {"settings": {**a["settings"], "TWO": "2"}}),
]


@pytest.mark.parametrize("read,write,first,second", SAVES, ids=[s[1] for s in SAVES])
def test_the_second_of_two_pages_does_not_write_the_first_ones_change_away(console, read, write, first, second):
    page = console.get(read).json()                      # two admins open the page
    version = page["loaded_version"]
    assert console.put(write, json=first(page), headers={HEADER: version}).status_code == 200
    after_first = console.get(read).json()
    assert after_first["loaded_version"] != version

    late = console.put(write, json=second(page), headers={HEADER: version})
    assert late.status_code == 409 and "after this page loaded them" in late.json()["detail"]
    assert console.get(read).json() == after_first       # nothing was written

    again = console.put(write, json=second(after_first), headers={HEADER: after_first["loaded_version"]})      # reload, change, save
    assert again.status_code == 200


@pytest.mark.parametrize("read,write,first,second", SAVES, ids=[s[1] for s in SAVES])
def test_a_page_that_does_not_say_what_it_loaded_is_refused(console, read, write, first, second):
    """A browser tab that is still open from before this check existed is exactly such an old page."""
    page = console.get(read).json()
    assert console.put(write, json=first(page)).status_code == 409
    assert console.get(read).json() == page


def test_a_page_may_save_twice_with_the_version_its_first_save_answered(console):
    page = console.get("/api/config").json()
    saved = console.put("/api/config", json={**page["fields"], "mtls_port": 7500}, headers={HEADER: page["loaded_version"]}).json()
    assert saved["loaded_version"] == console.get("/api/config").json()["loaded_version"]
    assert console.put("/api/config", json={**page["fields"], "mtls_port": 7501}, headers={HEADER: saved["loaded_version"]}).status_code == 200


def test_a_cut_says_which_version_it_replaced(console, monkeypatch):
    """The form stays open over a cut. It may go on only when nothing but the cut changed since it was loaded."""
    page = console.get("/api/config").json()
    body = {**page["fields"], "partners": ["lv", "pl"], "trusted_peers": ["p1"]}
    before = console.put("/api/config", json=body, headers={HEADER: page["loaded_version"]}).json()["loaded_version"]
    cut = console.post("/api/config/cut", json={"kind": "partner", "name": "lv", "reason": "left the exercise", "confirm": "CUT lv"}).json()
    assert cut["apply"]["replaced_version"] == before
    assert cut["apply"]["loaded_version"] == console.get("/api/config").json()["loaded_version"] != before


def test_the_rollout_that_runs_by_itself_does_not_make_an_open_page_old(console):
    page = console.get("/api/fleet/intent").json()
    console.intent.update(state="open", note="wave 1 of 3")
    assert console.get("/api/fleet/intent").json()["loaded_version"] == page["loaded_version"]


def test_a_person_without_the_role_is_refused_before_the_version_is_compared(console):
    console.app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(id="u2", role="readonly", username="guest", is_active=True)
    for _read, write, *_ in SAVES:
        assert console.put(write, json={}).status_code == 403, write


def test_two_writes_never_run_at_the_same_time():
    """Approve, Cut and the forms all read the config, change it and write it: the second one must read what the first one wrote."""
    running, most = [], []

    async def write(_request):
        running.append(1)
        most.append(len(running))
        await asyncio.sleep(0.01)
        running.pop()
        return SimpleNamespace(status_code=200)

    async def body():
        return b""

    def request(path):
        return SimpleNamespace(method="POST", url=SimpleNamespace(path=path), body=body)

    async def both():
        await asyncio.gather(*(gateway_sync.guard_writes(request(p), write) for p in
                               ("/api/config/cut", "/api/fleet/pending/x/approve", "/api/fleet/registry/x", "/api/config")))
    asyncio.run(both())
    asyncio.run(both())      # and not only for the first event loop
    assert max(most) == 1 and gateway_sync._WRITES["active"] == 0


def test_a_client_that_never_ends_its_request_does_not_hold_up_the_saves_of_others():
    app = FastAPI()
    app.middleware("http")(gateway_sync.guard_writes)

    @app.put("/api/config")
    async def save(body: dict):
        return body

    async def put(rest_comes):
        answered = []

        async def receive():
            if not rest_comes:
                await asyncio.Event().wait()
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(message):
            answered.append(message.get("status"))
        await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "PUT", "path": "/api/config", "raw_path": b"/api/config", "root_path": "",
                   "scheme": "http", "query_string": b"", "headers": [(b"content-type", b"application/json")], "client": ("127.0.0.1", 1), "server": ("x", 1)}, receive, send)
        return answered[0]

    async def both():
        slow = asyncio.create_task(put(rest_comes=False))
        await asyncio.sleep(0.05)
        try:
            assert gateway_sync._WRITES["active"] == 0
            return await asyncio.wait_for(put(rest_comes=True), 2)
        finally:
            slow.cancel()
    assert asyncio.run(both()) == 200
