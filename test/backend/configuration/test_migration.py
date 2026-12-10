# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Static contracts for the versioned system configuration migration."""

import re
from pathlib import Path

from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS

ROOT = Path(__file__).resolve().parents[3]
MERGED = ROOT / "deploy/sql/migrations/v2.9.0_merged_migrations.sql"


def _section(name: str) -> str:
    """Read one historical source section out of the consolidated bundle."""
    text = MERGED.read_text(encoding="utf-8")
    marker = f"-- Source migration: {name}"
    assert marker in text
    start = text.index(marker)
    end = text.find("-- Source migration: ", start + len(marker))
    block = text[start:] if end == -1 else text[start:end]
    return block.split("\n", 2)[2]


def _migration() -> str:
    return _section("v2.9.0_009_system_configuration.sql")


def _su_migration() -> str:
    return _section("v2.9.0_014_su_system_configuration.sql")


def test_sql_seed_matches_the_shared_catalog_exactly():
    sql = _migration()
    seeds = dict(re.findall(r"\('([A-Z_]+)',\s*'([^']+)'::jsonb\)", sql))
    expected = {
        key: str(value).lower() if isinstance(value, bool) else str(value)
        for key, value in {**EXPECTED_DEFAULTS, "MAX_SUPER_ADMIN_COUNT": 1}.items()
    }

    assert seeds == expected
    assert ".env" not in sql
    assert "os.getenv" not in sql


def test_migration_defines_one_audited_scalar_table_and_safe_seed_protocol():
    sql = _migration()

    assert sql.count("CREATE TABLE IF NOT EXISTS nexent.sys_configuration_t") == 1
    assert "configuration_value JSONB NOT NULL" in sql
    assert "jsonb_typeof(configuration_value) IN ('number', 'boolean')" in sql
    for column in (
        "created_by",
        "create_time",
        "updated_by",
        "update_time",
        "delete_flag",
    ):
        assert column in sql
        assert re.search(
            rf"COMMENT ON COLUMN nexent\.sys_configuration_t\.{column} IS '[A-Z]", sql
        )
    assert "UNIQUE" not in sql.upper()
    assert "CREATE INDEX IF NOT EXISTS ix_sys_configuration_active_key" in sql
    assert "WHERE delete_flag = 'N'" in sql
    assert "pg_advisory_xact_lock(hashtext('nexent_system_configuration'))" in sql
    assert "WHERE NOT EXISTS" in sql
    assert "CREATE ROLE nexent_configuration_reader NOLOGIN" in sql
    assert (
        "GRANT SELECT ON nexent.sys_configuration_t TO nexent_configuration_reader"
        in sql
    )
    assert "GRANT USAGE ON SCHEMA nexent TO nexent_configuration_reader" in sql
    assert "role_permission_t" not in sql
    assert "'OPS_ADMIN'" not in sql
    assert "'/system-config'" not in sql


def test_su_migration_retires_key_and_revokes_only_ops_configuration_grants():
    sql = _su_migration()

    assert "configuration_key = 'MAX_SUPER_ADMIN_COUNT'" in sql
    assert "delete_flag = 'Y'" in sql
    assert "user_role = 'OPS'" in sql
    assert "permission_type = 'OPS.CONFIGURATION'" in sql
    assert "permission_subtype = '/ops/configuration'" in sql
    assert "user_role = 'SU'" not in sql


def test_model_matches_migration_shape():
    from infrastructure.system_configuration.models import SystemConfiguration

    table = SystemConfiguration.__table__
    assert table.name == "sys_configuration_t"
    assert table.schema == "nexent"
    assert table.c.configuration_key.comment
    assert table.c.configuration_value.comment
    for column in (
        "created_by",
        "create_time",
        "updated_by",
        "update_time",
        "delete_flag",
    ):
        assert column in table.c
    index = next(
        item for item in table.indexes if item.name == "ix_sys_configuration_active_key"
    )
    assert not index.unique
    assert [column.name for column in index.columns] == ["configuration_key"]
    assert "delete_flag = 'N'" in str(index.dialect_options["postgresql"]["where"])


MARKER_MIGRATION = "v2.9.1_001_system_configuration_env_import_marker.sql"


def _marker_migration() -> str:
    return (ROOT / "deploy/sql/migrations" / MARKER_MIGRATION).read_text(encoding="utf-8")


def test_marker_migration_only_adds_one_unmigrated_column_to_the_existing_table():
    sql = _marker_migration()

    assert "ALTER TABLE nexent.sys_configuration_t" in sql
    assert "ADD COLUMN IF NOT EXISTS env_import_migrated" in sql
    assert "NOT NULL DEFAULT 'N'" in sql
    assert "CREATE TABLE" not in sql
    assert "INSERT INTO" not in sql
    assert "configuration_value" not in sql


def test_marker_migration_constrains_values_and_is_repeatable():
    sql = _marker_migration()

    assert "env_import_migrated IN ('N', 'Y')" in sql
    assert "COMMENT ON COLUMN nexent.sys_configuration_t.env_import_migrated" in sql
    assert "pg_constraint" in sql
    assert "IF NOT EXISTS" in sql


def test_model_exposes_the_marker_column_with_an_unmigrated_default():
    from infrastructure.system_configuration.models import SystemConfiguration

    column = SystemConfiguration.__table__.c.env_import_migrated

    assert column.nullable is False
    assert column.server_default.arg == "N"
    assert column.comment
