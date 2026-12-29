import os
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose"))

from api import app_links  # noqa: E402


def body(**kw):
    base = dict(name="Argo CD", url="https://argocd.test.lan", description="GitOps", group="Cluster", icon="Boxes")
    base.update(kw)
    return app_links.LinkBody(**base)


def test_a_good_tile_is_cleaned():
    got = app_links._clean(body(name="  Argo   CD "))
    assert got["name"] == "Argo CD" and got["group"] == "Cluster" and got["url"] == "https://argocd.test.lan"


@pytest.mark.parametrize("url", ["ftp://x.lan", "javascript:alert(1)", "https://user:pw@x.lan", "https://", "x.lan", "http://" + "a" * 600])
def test_bad_addresses_are_refused(url):
    with pytest.raises(HTTPException) as exc:
        app_links._clean(body(url=url))
    assert exc.value.status_code == 400


@pytest.mark.parametrize("field,value", [("name", ""), ("name", "x" * 49), ("description", "x" * 121), ("icon", "bad icon!"), ("name", "a\x07b")])
def test_bad_text_is_refused(field, value):
    with pytest.raises(HTTPException):
        app_links._clean(body(**{field: value}))


def test_empty_group_and_icon_fall_back():
    got = app_links._clean(body(group="", icon=""))
    assert got["group"] == "Other" and got["icon"] == "Globe"


def test_probe_counts_any_http_answer_as_up_and_silence_as_down():
    class Resp:
        def close(self): pass
    with patch("api.app_links.urllib.request.urlopen", return_value=Resp()):
        assert app_links._probe("https://a.lan") == "up"
    with patch("api.app_links.urllib.request.urlopen", side_effect=urllib.error.HTTPError("u", 401, "no", {}, None)):
        assert app_links._probe("https://a.lan") == "up"
    with patch("api.app_links.urllib.request.urlopen", side_effect=urllib.error.URLError("refused")):
        assert app_links._probe("https://a.lan") == "down"
