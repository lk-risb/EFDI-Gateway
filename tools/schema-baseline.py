#!/usr/bin/env python3
"""Write tests/fixtures/schema-baseline.json: the admin database's tables and columns as of the last release.

tests/test_schema_baseline.py fails when a model gains a column on an existing table that is not in ADDED_COLUMNS (api/main.py): create_all never adds
a column, so an upgraded gateway would answer 500 on every query of that table (fleet_intent.wave_pct did, 2026-11-04). Run this right after cutting a
release (tools/release.sh), and commit the file: the baseline is what the NEXT upgrade starts from.
"""
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in (("ZENOH_ADMIN_DB_USER", "x"), ("ZENOH_ADMIN_DB_PASSWORD", "x"), ("ZENOH_ADMIN_SECRET_KEY", "x"), ("PARTNER_NAMESPACE", "hq")):
    os.environ.setdefault(key, value)
from api.models import Base  # noqa: E402

snapshot = {name: sorted(column.name for column in table.c) for name, table in sorted(Base.metadata.tables.items())}
path = ROOT / "tests" / "fixtures" / "schema-baseline.json"
path.write_text(json.dumps(snapshot, indent=1, sort_keys=True) + "\n")
print("wrote", path.relative_to(ROOT), "-", len(snapshot), "tables")
