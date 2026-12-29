"""Child gateways ("federation") are gone: a gateway has no enrolled children. This pins what was removed and what must stay."""

import json
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = ROOT / "compose" / "zenoh-admin" / "api"

# A subprocess: importing api.main in this process would fix every api module's paths before other tests set theirs.
_DUMP = """
import json
from api.main import app
print(json.dumps({path: {m: bool(o.get("security")) for m, o in ops.items()} for path, ops in app.openapi()["paths"].items()}))
"""


def _paths() -> dict:
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([*sys.path, str(ROOT / "compose" / "zenoh-admin")]),
               ZENOH_ADMIN_DB_USER="test", ZENOH_ADMIN_DB_PASSWORD="test", ZENOH_ADMIN_SECRET_KEY="test-secret", PARTNER_NAMESPACE="hq")
    out = subprocess.run([sys.executable, "-c", _DUMP], env=env, capture_output=True, text=True, check=True)
    line = out.stdout.splitlines()[-1]
    return json.loads(line[line.index("{"):])      # some environments put a timestamp before every printed line


def test_child_gateway_routes_are_gone_and_the_rest_stays():
    paths = _paths()
    gone = sorted(p for p in paths if p.startswith(("/api/federation", "/api/trust")))
    assert not gone, gone
    for path in ("/api/pki/status", "/api/pki/invitations", "/api/pki/enroll", "/api/config", "/api/topology", "/api/fleet/signers",
                 "/api/intent/fetch", "/api/deploy-credentials/fetch", "/api/edge-control/send", "/api/gateway-sync/fetch", "/api/certs/current"):
        assert path in paths, path


def test_the_routes_without_a_login_are_exactly_these():
    public = {f"{method} {path}" for path, ops in _paths().items() for method, secured in ops.items() if not secured}
    assert public == {
        "post /auth/login", "post /auth/refresh", "post /auth/logout", "get /auth/oidc/config", "get /auth/oidc/login", "get /auth/oidc/callback",
        "get /api/branding", "get /api/branding/logo/{filename}",
        "post /api/pki/enroll", "post /api/intent/fetch", "post /api/deploy-credentials/fetch", "post /api/gateway-sync/fetch",
    }


def test_the_modules_and_their_subscribers_are_gone():
    for name in ("federation", "federation_apply", "federation_status", "federation_relay", "federation_paths", "trust_api", "managed_acl", "acl_policy"):
        assert not (API / f"{name}.py").exists(), name
    main = (API / "main.py").read_text(encoding="utf-8")
    assert "_subscriber(loop)" not in main
