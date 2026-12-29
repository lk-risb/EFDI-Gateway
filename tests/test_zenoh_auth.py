import json
import os
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "compose"
sys.path.insert(0, str(ROOT / "zenoh-admin"))
sys.path.insert(0, str(ROOT / "control"))

from api import zenoh_auth as admin_auth  # noqa: E402
import zenoh_auth as control_auth  # noqa: E402


class Conf:
    def __init__(self):
        self.items = {}

    def insert_json5(self, key, value):
        self.items[key] = json.loads(value)


def _setup(module, tmp_path, monkeypatch, router_config):
    credentials = tmp_path / "link-credentials.json"
    credentials.write_text(json.dumps({"local": {"username": "local-ab", "password": "secret"}}))
    config = tmp_path / "config.json5"
    config.write_text(router_config)
    monkeypatch.setenv("ZENOH_CONFIG_PATH", str(config))
    monkeypatch.setenv("EFDI_LINK_SECRET_PATH", str(credentials))
    if hasattr(module, "_PATH"):
        monkeypatch.setattr(module, "_PATH", credentials)


def test_no_credential_offered_when_router_does_not_enforce_it(tmp_path, monkeypatch):
    for module in (admin_auth, control_auth):
        _setup(module, tmp_path, monkeypatch, '{\n  // usrpwd is only mentioned in a comment\n  transport: { link: {} },\n}\n')
        conf = Conf()
        module.apply_zenoh_auth(conf)
        assert conf.items == {}, module.__name__


def test_credential_offered_when_router_enforces_it(tmp_path, monkeypatch):
    for module in (admin_auth, control_auth):
        _setup(module, tmp_path, monkeypatch, '{\n  transport: {\n    auth: {\n      usrpwd: { dictionary_file: "/x" },\n    },\n  },\n}\n')
        conf = Conf()
        module.apply_zenoh_auth(conf)
        assert conf.items["transport/auth/usrpwd"]["user"] == "local-ab", module.__name__
