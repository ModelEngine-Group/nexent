# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The group hierarchy migration declares the columns the ORM model reads, and is repeatable."""

from pathlib import Path

from sqlalchemy import Integer, String

from infrastructure.rdb.account_record import TenantGroupInfo

MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "deploy/sql/migrations/v2.9.1_022_group_hierarchy.sql"
)
TABLE = "nexent.tenant_group_info_t"


def test_group_hierarchy_migration_adds_the_model_columns_idempotently():
    """Every hierarchy column of the model has a matching ADD COLUMN IF NOT EXISTS."""
    sql = MIGRATION.read_text(encoding="utf-8")
    columns = TenantGroupInfo.__table__.c

    assert "ADD COLUMN IF NOT EXISTS parent_group_id INTEGER" in sql
    assert "ADD COLUMN IF NOT EXISTS group_path VARCHAR(128)" in sql
    for name in ("parent_group_id", "group_path"):
        assert f"COMMENT ON COLUMN {TABLE}.{name}" in sql

    # The column types follow the model, so a row written by the application
    # always fits what the database accepts.
    assert type(columns.parent_group_id.type) is Integer
    assert type(columns.group_path.type) is String
    assert columns.group_path.type.length == 128
    assert columns.parent_group_id.nullable and columns.group_path.nullable


def test_group_hierarchy_migration_backfills_only_rows_without_a_path():
    """Existing groups become top-level, and a second run leaves their paths alone."""
    sql = MIGRATION.read_text(encoding="utf-8")

    updates = [part for part in sql.split(";") if f"UPDATE {TABLE}" in part]
    assert len(updates) == 1
    update = updates[0]
    assert "SET group_path = '/' || group_id::text || '/'" in update
    assert "parent_group_id = NULL" in update
    assert update.rstrip().endswith("WHERE group_path IS NULL")
