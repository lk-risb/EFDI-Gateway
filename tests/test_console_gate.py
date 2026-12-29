"""What sits behind the console's login: the API docs are off by default, the video signalling route is checked by the proxy, and the check exists."""

import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")


def test_interactive_api_docs_are_off_unless_asked_for():
    os.environ.pop("EFDI_API_DOCS", None)
    sys.modules.pop("api.main", None)
    from api.main import app
    assert app.docs_url is None and app.redoc_url is None and app.openapi_url is None


def test_the_proxy_asks_the_api_before_it_forwards_video_signalling():
    caddy = (ROOT / "compose" / "zenoh-admin" / "Caddyfile").read_text(encoding="utf-8")
    block = caddy[caddy.index("handle_path /mediamtx-whep/*"):]
    block = block[:block.index("reverse_proxy 127.0.0.1:8889")]
    assert "forward_auth 127.0.0.1:8895" in block and "uri /auth/verify" in block
    # and only playback: from Caddy's loopback address a .../whip call would publish without a password
    rule = re.search(r"@not_whep not path_regexp (\S+)\n\s*respond @not_whep 404", block)
    assert rule
    for path, passes in {"/cam1/whep": True, "/a/b/whep/5f0c2f1e-0000-4000-8000-1234567890ab": True, "/cam1/whip": False,
                         "/x/whep/whip": False, "/cam1/whip/5f0c2f1e-0000-4000-8000-1234567890ab": False, "/cam1/": False}.items():
        assert bool(re.search(rule[1], path)) is passes, path


def test_mediamtx_signalling_listens_on_loopback_only():
    # Otherwise :8889 can be called directly and the proxy's login check is skipped.
    conf = (ROOT / "compose" / "bridges" / "vendors" / "mediamtx" / "mediamtx.yml").read_text(encoding="utf-8")
    assert "\nwebrtcAddress: 127.0.0.1:8889" in conf


def test_verify_route_needs_a_valid_user():
    import inspect
    from api import auth, deps
    source = inspect.getsource(auth.verify)
    assert "Depends(get_current_user)" in source
    assert any(r.path == "/auth/verify" and "GET" in r.methods for r in auth.router.routes)
    assert deps.get_current_user.__name__ == "get_current_user"


def test_no_script_waits_for_the_api_docs_to_know_the_api_is_up():
    for name in ("scrub_admin_secret.sh", "_selftest.sh", "install.sh", "reinstall.sh", "update.sh", "health.sh", "start.sh"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "openapi.json" not in text, name + ": the docs are off by default, so this URL answers 404 on a normal gateway"
