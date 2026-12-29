import asyncio
import json
import os
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose" / "zenoh-admin"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compose"))

from api import radar_sites  # noqa: E402
from protocols.vendors.random import radar_privacy  # noqa: E402


class _Db:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        pass


def test_the_page_and_the_translators_agree_on_the_file(monkeypatch, tmp_path):
    monkeypatch.setattr(radar_sites, "_DIR", tmp_path)
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path / "pod"))
    (tmp_path / "pod" / "integrations").mkdir(parents=True)
    (tmp_path / "pod" / "integrations" / "radar").symlink_to(tmp_path)          # what the compose bind mount does
    radar_privacy._cache.clear()
    db, actor = _Db(), SimpleNamespace(id="u1")

    assert asyncio.run(radar_sites.list_radar_sites())["sensors"] == []
    assert radar_privacy.show_on_c2(112, 64) is False                            # nothing listed: hidden

    asyncio.run(radar_sites.set_radar_site(112, 64, radar_sites.Visibility(show_on_c2=True), db, actor))
    radar_privacy._cache.clear()
    assert radar_privacy.show_on_c2(112, 64) is True and radar_privacy.show_on_c2(112, 65) is False
    assert asyncio.run(radar_sites.list_radar_sites())["sensors"] == [{"sac": 112, "sic": 64, "show_on_c2": True}]
    assert db.added[-1].action == "radar_site_visibility" and "show_on_c2=True" in db.added[-1].detail

    asyncio.run(radar_sites.forget_radar_site(112, 64, db, actor))
    radar_privacy._cache.clear()
    assert radar_privacy.show_on_c2(112, 64) is False
    with pytest.raises(HTTPException) as caught:
        asyncio.run(radar_sites.forget_radar_site(112, 64, db, actor))
    assert caught.value.status_code == 404


def test_sac_sic_range_and_missing_directory_are_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(radar_sites, "_DIR", tmp_path)
    db, actor = _Db(), SimpleNamespace(id="u1")
    with pytest.raises(HTTPException) as caught:
        asyncio.run(radar_sites.set_radar_site(256, 0, radar_sites.Visibility(show_on_c2=True), db, actor))
    assert caught.value.status_code == 400
    monkeypatch.setattr(radar_sites, "_DIR", tmp_path / "missing")
    with pytest.raises(HTTPException) as caught:
        asyncio.run(radar_sites.set_radar_site(1, 2, radar_sites.Visibility(show_on_c2=True), db, actor))
    assert caught.value.status_code == 500


def test_translators_keep_sites_in_a_file_the_page_never_reads(monkeypatch, tmp_path):
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path))
    radar_privacy._cache.clear()
    radar_privacy.record_site(1, 2, 54.5, 24.5)
    assert radar_privacy.site_for(1, 2) == (54.5, 24.5)
    assert oct((tmp_path / "integrations" / "radar" / "sites.json").stat().st_mode & 0o777) == "0o600"
    assert "54.5" not in json.dumps(asyncio.run(radar_sites.list_radar_sites()))


def test_json_sensor_sources_share_the_file_without_erasing_the_radar_list(monkeypatch, tmp_path):
    monkeypatch.setattr(radar_sites, "_DIR", tmp_path)
    monkeypatch.setenv("POD_STATE_DIR", str(tmp_path / "pod"))
    (tmp_path / "pod" / "integrations").mkdir(parents=True)
    (tmp_path / "pod" / "integrations" / "radar").symlink_to(tmp_path)
    radar_privacy._cache.clear()
    db, actor = _Db(), SimpleNamespace(id="u1")
    asyncio.run(radar_sites.set_radar_site(112, 64, radar_sites.Visibility(show_on_c2=True), db, actor))
    asyncio.run(radar_sites.set_source("skyfortress", radar_sites.Visibility(show_on_c2=True), db, actor))
    radar_privacy._cache.clear()
    assert radar_privacy.show_source("skyfortress") is True and radar_privacy.show_source("other") is False
    assert radar_privacy.show_on_c2(112, 64) is True                              # writing a source kept the radar list
    asyncio.run(radar_sites.set_radar_site(1, 2, radar_sites.Visibility(show_on_c2=False), db, actor))
    radar_privacy._cache.clear()
    assert radar_privacy.show_source("skyfortress") is True                      # and the other way round
    assert asyncio.run(radar_sites.list_sources())["sources"] == [{"source": "skyfortress", "show_on_c2": True}]
    with pytest.raises(HTTPException) as caught:
        asyncio.run(radar_sites.set_source("bad name/../x", radar_sites.Visibility(show_on_c2=True), db, actor))
    assert caught.value.status_code == 400
