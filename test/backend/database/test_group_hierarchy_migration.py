# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The group hierarchy migration declares the columns the ORM model reads, and is repeatable."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "deploy/sql/migrations/v2.9.1_022_group_hierarchy_and_members.sql"
# The model file is read as source instead of being imported: importing it
# here would couple this check to the module stubs other database tests install.
MODEL = ROOT / "infrastructure/rdb/account_record.py"
MODEL_CLASS = "TenantGroupInfo"
TABLE = "nexent.tenant_group_info_t"


def _model_columns():
    """Map each column of the model class to its type expression and keyword arguments."""
    tree = ast.parse(MODEL.read_text(encoding="utf-8"))
    model_class = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == MODEL_CLASS
    )
    columns = {}
    for statement in model_class.body:
        if not (isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Call)):
            continue
        target, call = statement.targets[0], statement.value
        if isinstance(target, ast.Name) and ast.unparse(call.func) == "Column":
            columns[target.id] = {
                "type": ast.unparse(call.args[0]),
                "nullable": next(
                    (ast.unparse(keyword.value) for keyword in call.keywords
                     if keyword.arg == "nullable"),
                    None,
                ),
            }
    return columns


def test_group_hierarchy_migration_adds_the_model_columns_idempotently():
    """Every hierarchy column of the model has a matching ADD COLUMN IF NOT EXISTS."""
    sql = MIGRATION.read_text(encoding="utf-8")
    columns = _model_columns()

    assert columns["parent_group_id"] == {"type": "Integer", "nullable": "True"}
    assert columns["group_path"] == {"type": "String(128)", "nullable": "True"}
    # The migration follows the model, so a row written by the application
    # always fits what the database accepts.
    assert "ADD COLUMN IF NOT EXISTS parent_group_id INTEGER" in sql
    assert "ADD COLUMN IF NOT EXISTS group_path VARCHAR(128)" in sql
    for name in ("parent_group_id", "group_path"):
        assert f"COMMENT ON COLUMN {TABLE}.{name}" in sql


def test_group_hierarchy_migration_backfills_only_rows_without_a_path():
    """Existing groups become top-level, and a second run leaves their paths alone."""
    sql = MIGRATION.read_text(encoding="utf-8")

    updates = [part for part in sql.split(";") if f"UPDATE {TABLE}" in part]
    # The merged file also carries the top-level path repair update.
    backfills = [
        part for part in updates
        if "parent_group_id = NULL" in part and "WITH RECURSIVE" not in part
    ]
    assert len(backfills) == 1
    update = backfills[0]
    assert "SET group_path = '/' || group_id::text || '/'" in update
    assert update.rstrip().endswith("WHERE group_path IS NULL")
