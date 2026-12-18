# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Static contracts for the versioned system configuration migration."""

import re
from pathlib import Path

from infrastructure.system_configuration.env_import import ENV_IMPORT_KEYS
from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ROOT / "deploy/sql/migrations"
MERGED = ROOT / "deploy/sql/migrations/v2.9.0_merged_migrations.sql"

# Catalog keys that were added after the v2.9.0 bundle was frozen. The bundle
# is immutable, so each of them is seeded by the versioned migration named
# here; test_group_member_limit_migration.py checks those files.


def _migration_containing(key: str) -> str:
    matches = [
        path
        for path in MIGRATIONS.glob("*.sql")
        if "merged_migrations" not in path.name
        and f"'{key}'" in path.read_text(encoding="utf-8")
    ]
    assert len(matches) == 1, f"expected one migration for {key}, found {matches}"
    return matches[0].name


BATCH2_MIGRATION = _migration_containing("A2A_" "AGENT_INVOCATION_TIMEOUT_SECONDS")
LATER_SEEDS = {
    "MAX_GROUP_MEMBERS": "v2.9.1_022_group_hierarchy_and_members.sql",
    "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": BATCH2_MIGRATION,
    "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS": BATCH2_MIGRATION,
    "AGENT_AUTOMATION_LEASE_SECONDS": BATCH2_MIGRATION,
    "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS": BATCH2_MIGRATION,
    "DREAMING_SCHEDULER_POLL_SECONDS": BATCH2_MIGRATION,
    "DREAMING_SCHEDULER_LEASE_SECONDS": BATCH2_MIGRATION,
    "DREAMING_SCHEDULER_MAX_CONCURRENCY": BATCH2_MIGRATION,
    "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": BATCH2_MIGRATION,
    "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS": BATCH2_MIGRATION,
    "DOCUMENT_DELETE_DRAIN_TIMEOUT_S": BATCH2_MIGRATION,
    "DOCUMENT_DELETE_RETRY_INTERVAL_S": BATCH2_MIGRATION,
    "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS": BATCH2_MIGRATION,
    "MMR_LAMBDA": BATCH2_MIGRATION,
    "MMR_CANDIDATE_TOP_K": BATCH2_MIGRATION,
    "MMR_FINAL_TOP_K": BATCH2_MIGRATION,
    "MMR_DUPLICATE_THRESHOLD": BATCH2_MIGRATION,
    "MEMORY_TOKEN_BUDGET": BATCH2_MIGRATION,
    "RECENCY_HALF_LIFE_DAYS": BATCH2_MIGRATION,
    "DREAMING_MAX_AGE_DAYS": BATCH2_MIGRATION,
    "DREAMING_SUMMARIZATION_BACKOFF_BASE_SECONDS": BATCH2_MIGRATION,
    "HIDE_HOME_PAGE": BATCH2_MIGRATION,
    "TAG_DOCUMENT_PROJECTION_ENABLED": BATCH2_MIGRATION,
    "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS": BATCH2_MIGRATION,
}


def test_migrated_keys_are_removed_from_the_deployment_example():
    """Migrated keys leave the template; legacy .env values still import once."""
    example = (ROOT / "deploy/env/.env.example").read_text(encoding="utf-8")
    assignments = set(re.findall(r"(?m)^([A-Z0-9_]+)=", example))
    assert set(ENV_IMPORT_KEYS).isdisjoint(assignments)


SEED_ROW = r"\('([A-Z0-9_]+)',\s*'([^']+)'::jsonb\)"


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
    seeds = dict(re.findall(SEED_ROW, sql))
    bundled_defaults = {
        key: value
        for key, value in {**EXPECTED_DEFAULTS, "MAX_SUPER_ADMIN_COUNT": 1}.items()
        if key not in LATER_SEEDS
    }
    expected = {
        key: str(value).lower() if isinstance(value, bool) else str(value)
        for key, value in bundled_defaults.items()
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


def _normalized(statement: str) -> str:
    return " ".join(statement.replace(";", " ").split())


def test_import_ddl_is_the_historical_seed_table_verbatim():
    """The import creates the table before the migrations, so the shapes must match."""
    from infrastructure.system_configuration.env_import import CREATE_TABLE_SQL

    sql = _migration()
    start = sql.index("CREATE TABLE IF NOT EXISTS nexent.sys_configuration_t")
    end = sql.index(");", start) + 1

    assert _normalized(CREATE_TABLE_SQL) == _normalized(sql[start:end])


def test_import_creates_the_schema_and_never_replaces_an_existing_table():
    from infrastructure.system_configuration.env_import import (
        CREATE_SCHEMA_SQL,
        CREATE_TABLE_SQL,
    )

    assert CREATE_SCHEMA_SQL == "CREATE SCHEMA IF NOT EXISTS nexent"
    assert "IF NOT EXISTS" in CREATE_TABLE_SQL
    assert "DROP" not in CREATE_TABLE_SQL.upper()
    assert "ALTER" not in CREATE_TABLE_SQL.upper()
    assert "INSERT" not in CREATE_TABLE_SQL.upper()


def test_the_import_adds_no_column_to_the_configuration_table():
    from infrastructure.system_configuration.models import SystemConfiguration

    assert sorted(SystemConfiguration.__table__.c.keys()) == [
        "configuration_id",
        "configuration_key",
        "configuration_value",
        "create_time",
        "created_by",
        "delete_flag",
        "update_time",
        "updated_by",
    ]


def test_no_migration_file_is_added_for_the_environment_import():
    names = sorted(path.name for path in (ROOT / "deploy/sql/migrations").glob("*.sql"))

    assert not [name for name in names if "env_import" in name]


def test_batch_two_migration_seeds_exactly_the_new_catalog_defaults():
    batch_keys = set(LATER_SEEDS) - {"MAX_GROUP_MEMBERS"}
    path = ROOT / "deploy/sql/migrations" / BATCH2_MIGRATION
    sql = path.read_text(encoding="utf-8")
    seeds = dict(re.findall(SEED_ROW, sql))
    expected = {
        key: str(EXPECTED_DEFAULTS[key]).lower()
        if isinstance(EXPECTED_DEFAULTS[key], bool)
        else str(EXPECTED_DEFAULTS[key])
        for key in batch_keys
    }

    assert seeds == expected
    assert sql.count("BEGIN;") == 1
    assert sql.count("COMMIT;") == 1
    assert (
        sql.index("BEGIN;")
        < sql.index("pg_advisory_xact_lock")
        < sql.index("INSERT INTO")
        < sql.index("COMMIT;")
    )
    assert "WHERE NOT EXISTS" in sql
    assert "existing.configuration_key = seed.configuration_key" in sql
    assert "existing.delete_flag = 'N'" not in sql
    assert ".env" not in sql
