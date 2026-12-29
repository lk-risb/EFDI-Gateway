import asyncio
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

from api import device_labels  # noqa: E402
from api.models import DeviceLabel  # noqa: E402


class _Db:
    """Just enough of an AsyncSession: one table keyed by the primary key, and the pending audit rows."""

    def __init__(self):
        self.rows, self.audit = {}, []

    async def get(self, _model, key):
        return self.rows.get(key)

    def add(self, row):
        if isinstance(row, DeviceLabel):
            self.rows[row.key] = row
        else:
            self.audit.append(row)

    async def delete(self, row):
        self.rows.pop(row.key, None)

    async def commit(self):
        pass


def run(coro):
    return asyncio.run(coro)


def test_a_name_is_stored_changed_and_removed_and_each_change_is_audited():
    db, actor = _Db(), SimpleNamespace(id="u1")
    body = device_labels.LabelBody(key="XX/UNIT/edge-a", label="  Edge   A ")
    assert run(device_labels.set_label(body, db, actor)) == {"key": "XX/UNIT/edge-a", "label": "Edge A"}
    assert db.rows["XX/UNIT/edge-a"].label == "Edge A"
    run(device_labels.set_label(device_labels.LabelBody(key="XX/UNIT/edge-a", label="SitaWare"), db, actor))
    assert db.rows["XX/UNIT/edge-a"].label == "SitaWare"
    run(device_labels.set_label(device_labels.LabelBody(key="XX/UNIT/edge-a", label=""), db, actor))
    assert db.rows == {}
    assert len(db.audit) == 3


def test_removing_a_name_that_does_not_exist_changes_nothing():
    db = _Db()
    out = run(device_labels.set_label(device_labels.LabelBody(key="x", label=""), db, SimpleNamespace(id="u1")))
    assert out == {"key": "x", "label": ""} and db.audit == []


@pytest.mark.parametrize("key,label", [("", "A"), ("k" * 256, "A"), ("a\nb", "A"), ("k", "x" * 49), ("k", "a\x00b")])
def test_bad_keys_and_names_are_refused(key, label):
    with pytest.raises(HTTPException) as err:
        run(device_labels.set_label(device_labels.LabelBody(key=key, label=label), _Db(), SimpleNamespace(id="u1")))
    assert err.value.status_code == 400
