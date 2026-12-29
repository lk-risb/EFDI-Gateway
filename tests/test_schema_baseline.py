"""A column added to an existing table must be in ADDED_COLUMNS, or an upgraded gateway answers 500 (create_all never adds columns).

The baseline is the schema of the last release (tools/schema-baseline.py, refreshed after each release)."""
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
for key, value in (("ZENOH_ADMIN_DB_USER", "test"), ("ZENOH_ADMIN_DB_PASSWORD", "test"), ("ZENOH_ADMIN_SECRET_KEY", "test-secret"), ("PARTNER_NAMESPACE", "hq")):
    os.environ.setdefault(key, value)

import ast  # noqa: E402

from api.models import Base  # noqa: E402

# Read from the source, not imported: importing api.main loads every api module early and fixes their module-level paths before other tests set theirs.
ADDED_COLUMNS = next(ast.literal_eval(node.value) for node in ast.parse((ROOT / "compose" / "zenoh-admin" / "api" / "main.py").read_text()).body
                     if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "ADDED_COLUMNS")


def test_new_columns_on_old_tables_are_listed_for_upgrade():
    baseline = json.loads((ROOT / "tests" / "fixtures" / "schema-baseline.json").read_text())
    covered = {(table, column) for table, column, _ddl in ADDED_COLUMNS}
    missing = []
    for table, columns in baseline.items():
        if table not in Base.metadata.tables:
            continue
        for column in Base.metadata.tables[table].c:
            if column.name not in columns and (table, column.name) not in covered:
                missing.append(f"{table}.{column.name}")
    assert not missing, f"columns on tables that already exist in the last release but not in ADDED_COLUMNS (api/main.py): {missing}"
