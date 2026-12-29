import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="nvg-import-")
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
os.environ["EFDI_SITAWARE_NVG_IMPORT_PATH"] = os.path.join(_TMP, "sitaware-nvg-import.json")
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose"))

from api import sitaware_nvg_import as api  # noqa: E402

SECRET = "https://sw-a.example/track-server/rest/v1/nvg/export2.0/j4jkSECRETID"
ACTOR = SimpleNamespace(id="u1")


@pytest.fixture(autouse=True)
def clean_file():
    for path in (api._PATH, api._STATUS_PATH):
        path.unlink(missing_ok=True)
    yield


def run(coro):
    return asyncio.run(coro)


def create(**kw):
    body = api.NvgTargetIn(**{"name": "sw-a", "url": SECRET, **kw})
    with patch.object(api, "write_audit", AsyncMock()) as audit, patch.object(api, "_control_async", AsyncMock()) as ctl:
        out = run(api.create_target(body, db=None, actor=ACTOR))
    return out, audit, ctl


def test_create_stores_the_url_privately_and_never_returns_it():
    out, audit, ctl = create()
    assert out.host == "sw-a.example" and out.enabled and out.tls_verify
    assert "SECRETID" not in out.model_dump_json()
    assert api._PATH.stat().st_mode & 0o037 == 0   # owner rw, group read (the service user), nobody else
    assert json.loads(api._PATH.read_text())["targets"][0]["url"] == SECRET
    assert "SECRETID" not in repr(audit.call_args)          # the audit trail carries the name only
    ctl.assert_awaited_once()                                # the one bridge is started


def test_list_hides_the_url_and_merges_status():
    out, _, _ = create()
    api._STATUS_PATH.write_text(json.dumps({out.id: {"ok": True, "published": 3}}))
    rows = run(api.list_targets(_=None))
    assert rows[0].status == {"ok": True, "published": 3}
    assert "SECRETID" not in rows[0].model_dump_json()


def test_duplicate_name_is_refused():
    create()
    with pytest.raises(HTTPException) as exc:
        create()
    assert exc.value.status_code == 409


@pytest.mark.parametrize("url", ["http://sw.example/x", "ftp://sw.example/x", "https://", "sw.example", "https://a b/x", "https://" + "a" * 1100])
def test_bad_urls_are_refused(url):
    with pytest.raises(ValidationError):
        api.NvgTargetIn(name="x", url=url)


def test_plain_http_only_when_the_lab_switch_is_set(monkeypatch):
    monkeypatch.setenv("SITAWARE_NVG_ALLOW_INSECURE_HTTP", "1")
    assert api.NvgTargetIn(name="x", url="http://sw.example/x").url == "http://sw.example/x"


@pytest.mark.parametrize("name", ["", "Bad Name", "-x", "x-", "a" * 70, "under_score"])
def test_bad_names_are_refused(name):
    with pytest.raises(ValidationError):
        api.NvgTargetIn(name=name, url=SECRET)


def test_ca_file_must_be_absolute():
    with pytest.raises(ValidationError):
        api.NvgTargetIn(name="x", url=SECRET, ca_file="relative/ca.pem")
    assert api.NvgTargetIn(name="x", url=SECRET, ca_file="/etc/ssl/ca.pem").ca_file == "/etc/ssl/ca.pem"


def test_update_and_delete_keep_the_file_consistent():
    out, _, _ = create()
    with patch.object(api, "write_audit", AsyncMock()), patch.object(api, "_control_async", AsyncMock()):
        updated = run(api.update_target(out.id, api.NvgTargetUpdate(enabled=False, tls_verify=False), db=None, actor=ACTOR))
        assert not updated.enabled and not updated.tls_verify
        assert json.loads(api._PATH.read_text())["targets"][0]["url"] == SECRET   # untouched
        assert run(api.delete_target(out.id, db=None, actor=ACTOR)) == {"status": "deleted"}
        with pytest.raises(HTTPException):
            run(api.delete_target(out.id, db=None, actor=ACTOR))
    assert json.loads(api._PATH.read_text())["targets"] == []


def test_a_disabled_target_does_not_start_the_bridge():
    _, _, ctl = create(enabled=False)
    ctl.assert_not_awaited()


def test_the_shapes_switch_is_stored_and_changeable():
    out, _, _ = create(shapes=True)
    assert out.shapes is True and json.loads(api._PATH.read_text())["targets"][0]["shapes"] is True
    with patch.object(api, "write_audit", AsyncMock()), patch.object(api, "_control_async", AsyncMock()):
        assert run(api.update_target(out.id, api.NvgTargetUpdate(shapes=False), db=None, actor=ACTOR)).shapes is False
    assert create(name="other")[0].shapes is False       # off unless asked for
