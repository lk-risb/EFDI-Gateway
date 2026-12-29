"""An id beyond what the database column holds is a bad request, not a server error (found by sending every endpoint random values)."""
import os

os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import app_links
from api.db import get_db
from api.deps import get_current_user


class _NoRow:
    async def get(self, model, key):
        assert -2 ** 31 <= key < 2 ** 31, "PostgreSQL refuses this"
        return None


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(app_links.router)
    app.dependency_overrides[get_db] = lambda: _NoRow()
    app.dependency_overrides[get_current_user] = lambda: type("User", (), {"id": "u", "role": "superadmin", "username": "a"})()
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("number,answer", [(5, 404), (2 ** 31 - 1, 404), (2 ** 31, 422), (2 ** 63, 422), (0, 422), (-1, 422)])
def test_the_id_of_a_link_stays_in_the_range_of_the_column(client, number, answer):
    assert client.delete(f"{app_links.router.prefix}/{number}").status_code == answer
    assert client.put(f"{app_links.router.prefix}/{number}", json={"name": "a", "url": "https://example.org"}).status_code == answer
