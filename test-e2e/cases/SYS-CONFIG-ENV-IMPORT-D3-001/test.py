# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real PostgreSQL integration for the upgrade environment import."""

import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import psycopg2
import pytest
from psycopg2.extensions import parse_dsn
from infrastructure.system_configuration.catalog import (
    DEFAULT_CATALOG,
)
from infrastructure.system_configuration.env_import import import_environment_values
from infrastructure.system_configuration.models import RESOURCE_DENYLIST_KEY
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

DATABASE_URL = os.environ["NEXENT_SYSTEM_CONFIG_TEST_DATABASE_URL"]
SQL_ROOT = Path(__file__).resolve().parents[3] / "deploy/sql"
REPO_ROOT = Path(__file__).resolve().parents[3]
MARKER_MIGRATION = SQL_ROOT / "migrations" / "v2.9.1_001_system_configuration_env_import_marker.sql"
LAUNCHER = SQL_ROOT.parent / "common" / "start-backend.sh"
# Apply the real deployment order so the configuration sections run against the
# schema they were written for.
MIGRATIONS = (SQL_ROOT / "init.sql",) + tuple(
    sorted((SQL_ROOT / "migrations").glob("*.sql"))
)
MANAGED_KEYS = tuple(DEFAULT_CATALOG.defaults)


@pytest.fixture(scope="module")
def engine():
    engine = create_engine(DATABASE_URL, hide_parameters=True, pool_pre_ping=True)
    _apply_migrations()
    yield engine
    engine.dispose()


def _apply_migrations():
    connection = psycopg2.connect(**parse_dsn(DATABASE_URL))
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("CREATE SCHEMA IF NOT EXISTS nexent")
            cursor.execute(
                "CREATE TABLE IF NOT EXISTS nexent.schema_migrations ("
                "migration_id text PRIMARY KEY, checksum text NOT NULL, "
                "status text NOT NULL DEFAULT 'applied', "
                "executed_at timestamptz NOT NULL DEFAULT now(), "
                "app_version text, source_file text)"
            )
            for path in MIGRATIONS:
                cursor.execute(path.read_text(encoding="utf-8"))
    finally:
        connection.close()


def _reset(engine):
    """Restore every managed key to its default and clear the import marker."""
    with engine.begin() as connection:
        for key, value in DEFAULT_CATALOG.defaults.items():
            connection.execute(
                text(
                    "UPDATE nexent.sys_configuration_t "
                    "SET configuration_value = to_jsonb(:value), "
                    "    env_import_migrated = 'N', "
                    "    updated_by = 'system', "
                    "    create_time = CURRENT_TIMESTAMP, update_time = CURRENT_TIMESTAMP "
                    "WHERE configuration_key = :key AND delete_flag = 'N'"
                ),
                {"key": key, "value": value},
            )
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key"
            ),
            {"key": RESOURCE_DENYLIST_KEY},
        )


def _stored(engine, key):
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT configuration_value, env_import_migrated "
                "FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key AND delete_flag = 'N'"
            ),
            {"key": key},
        ).one()
    return row[0], row[1]


def _run_import(engine, environment):
    previous = {key: os.environ.get(key) for key in MANAGED_KEYS}
    try:
        for key in MANAGED_KEYS:
            os.environ.pop(key, None)
        os.environ.update(environment)
        with Session(engine) as session:
            written = import_environment_values(session)
            session.commit()
        return written
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_upgrade_imports_environment_values_over_sql_defaults(engine):
    _reset(engine)

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500", "LLM_INCLUDE_LOGPROBS": "true"})

    assert written == {"MAX_TENANT_COUNT": 500, "LLM_INCLUDE_LOGPROBS": True}
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")
    assert _stored(engine, "LLM_INCLUDE_LOGPROBS") == (True, "Y")
    # Keys left unset keep the SQL default and are still marked migrated.
    assert _stored(engine, "MAX_CONVERSATION_TURNS") == (
        DEFAULT_CATALOG.defaults["MAX_CONVERSATION_TURNS"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_value_wins_over_environment_value(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t "
                "SET configuration_value = to_jsonb(300) "
                "WHERE configuration_key = 'MAX_TENANT_COUNT' AND delete_flag = 'N'"
            )
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert written == {}
    assert _stored(engine, "MAX_TENANT_COUNT") == (300, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_save_back_to_the_default_still_wins_over_the_environment(engine):
    """A page save that restores the default must still block the environment."""
    _reset(engine)
    from infrastructure.system_configuration.repository import (
        SystemConfigurationRepository,
    )

    repository = SystemConfigurationRepository()
    for value in (300, DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]):
        with Session(engine) as session:
            repository.save_changes(session, {"MAX_TENANT_COUNT": value}, actor="ops-user")
            session.commit()

    # The stored value is the default again, but the page owns the row.
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "N",
    )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert written == {}
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_save_by_an_operator_named_system_still_wins(engine):
    """The seed judgement must not be forgeable by an operator id."""
    _reset(engine)
    from infrastructure.system_configuration.repository import (
        SystemConfigurationRepository,
    )

    repository = SystemConfigurationRepository()
    for value in (555, DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]):
        with Session(engine) as session:
            repository.save_changes(session, {"MAX_TENANT_COUNT": value}, actor="system")
            session.commit()

    written = _run_import(engine, {"MAX_TENANT_COUNT": "321"})

    assert written == {}
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_owned_key_with_an_invalid_environment_value_does_not_block_the_batch(engine):
    """A page-owned key is never read, so its stale value cannot reject the batch."""
    _reset(engine)
    from infrastructure.system_configuration.repository import (
        SystemConfigurationRepository,
    )

    with Session(engine) as session:
        SystemConfigurationRepository().save_changes(
            session, {"MAX_GROUPS_PER_TENANT": 2000}, actor="ops-user"
        )
        session.commit()

    written = _run_import(
        engine, {"MAX_GROUPS_PER_TENANT": "not-an-integer", "MAX_TENANT_COUNT": "500"}
    )

    assert written == {"MAX_TENANT_COUNT": 500}
    assert _stored(engine, "MAX_GROUPS_PER_TENANT") == (2000, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_migrated_keys_are_never_imported_again(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    # A second upgrade after the operator edits .env again must not re-import.
    written = _run_import(engine, {"MAX_TENANT_COUNT": "900"})

    assert written == {}
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_next_batch_keys_enter_the_scope_when_unmigrated(engine):
    _reset(engine)
    _run_import(engine, {})
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES ('MAX_TENANT_COUNT_BATCH2', to_jsonb(100), 'system', 'system', 'N')"
            )
        )

    # A later migration inserting a new key must leave it unmigrated.
    marker = _stored(engine, "MAX_TENANT_COUNT_BATCH2")[1]

    try:
        assert marker == "N"
    finally:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM nexent.sys_configuration_t "
                    "WHERE configuration_key = 'MAX_TENANT_COUNT_BATCH2'"
                )
            )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_second_batch_key_is_imported_without_touching_the_first_batch(engine):
    """A later batch imports its own key while the first batch stays untouched."""
    _reset(engine)
    new_key = "MAX_SKILLS_PER_TENANT"
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET env_import_migrated = 'Y' "
                "WHERE delete_flag = 'N' AND configuration_key <> :key"
            ),
            {"key": new_key},
        )
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET configuration_value = to_jsonb(300) "
                "WHERE configuration_key = 'MAX_TENANT_COUNT' AND delete_flag = 'N'"
            )
        )
        connection.execute(
            text("DELETE FROM nexent.sys_configuration_t WHERE configuration_key = :key"),
            {"key": new_key},
        )
        # A later migration inserts the key without naming the marker column.
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES (:key, to_jsonb(:value), 'system', 'system', 'N')"
            ),
            {"key": new_key, "value": DEFAULT_CATALOG.defaults[new_key]},
        )

    assert _stored(engine, new_key)[1] == "N"

    written = _run_import(engine, {new_key: "2500", "MAX_TENANT_COUNT": "900"})

    assert written == {new_key: 2500}
    assert _stored(engine, new_key) == (2500, "Y")
    # The first batch is already migrated: its page value survives the new .env edit.
    assert _stored(engine, "MAX_TENANT_COUNT") == (300, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_migrated_key_with_an_invalid_environment_value_does_not_block_a_new_key(engine):
    """A stale invalid value on a migrated key must never reject the next batch."""
    _reset(engine)
    _run_import(engine, {})
    new_key = "MAX_SKILLS_PER_TENANT"
    with engine.begin() as connection:
        # A later batch inserts a fresh row, exactly like a migration would.
        connection.execute(
            text("DELETE FROM nexent.sys_configuration_t WHERE configuration_key = :key"),
            {"key": new_key},
        )
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES (:key, to_jsonb(:value), 'system', 'system', 'N')"
            ),
            {"key": new_key, "value": DEFAULT_CATALOG.defaults[new_key]},
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "bad", new_key: "2500"})

    assert written == {new_key: 2500}
    assert _stored(engine, new_key) == (2500, "Y")
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_invalid_environment_value_skips_only_its_own_key(engine):
    """One bad environment value must not hold back the rest of the upgrade."""
    _reset(engine)

    written = _run_import(
        engine, {"MAX_TENANT_COUNT": "500", "MAX_CONVERSATION_TURNS": "0"}
    )

    assert written == {"MAX_TENANT_COUNT": 500}
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")
    # The skipped key keeps the SQL default and is still evaluated exactly once.
    assert _stored(engine, "MAX_CONVERSATION_TURNS") == (
        DEFAULT_CATALOG.defaults["MAX_CONVERSATION_TURNS"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_wholly_invalid_environment_keeps_the_database_defaults(engine):
    """Even with no usable value the batch completes and every key is evaluated."""
    _reset(engine)

    written = _run_import(
        engine,
        {"MAX_TENANT_COUNT": "bad", "MCP_REQUEST_TIMEOUT_SECONDS": "nan"},
    )

    assert written == {}
    for key, default in DEFAULT_CATALOG.defaults.items():
        assert _stored(engine, key) == (default, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_invalid_environment_value_keeps_the_startup_command_successful(engine, monkeypatch, caplog):
    """A bad environment value is a per-key skip, not a failed import."""
    _reset(engine)
    from backend.management.cli import import_env_system_config
    from infrastructure.system_configuration.database import ConfigurationDatabase

    monkeypatch.setattr(
        import_env_system_config,
        "configuration_database",
        ConfigurationDatabase(session_factory=lambda: Session(engine)),
    )
    for key in MANAGED_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MAX_TENANT_COUNT", "500")
    monkeypatch.setenv("MAX_CONVERSATION_TURNS", "0")

    with caplog.at_level("WARNING"):
        assert import_env_system_config.main() == 0

    assert "Skipping the environment import of MAX_CONVERSATION_TURNS" in caplog.text
    assert "will retry on the next start" not in caplog.text
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")
    assert _stored(engine, "MAX_CONVERSATION_TURNS") == (
        DEFAULT_CATALOG.defaults["MAX_CONVERSATION_TURNS"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_command_commits_the_imported_values(engine, monkeypatch):
    """The startup command must commit through the shared database ownership."""
    _reset(engine)
    from backend.management.cli import import_env_system_config
    from infrastructure.system_configuration.database import ConfigurationDatabase

    monkeypatch.setattr(
        import_env_system_config,
        "configuration_database",
        ConfigurationDatabase(session_factory=lambda: Session(engine)),
    )
    for key in MANAGED_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MAX_TENANT_COUNT", "500")
    monkeypatch.setenv("LLM_INCLUDE_LOGPROBS", "1")

    assert import_env_system_config.main() == 0

    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")
    assert _stored(engine, "LLM_INCLUDE_LOGPROBS") == (False, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_mid_write_database_failure_rolls_back_the_whole_batch(engine, monkeypatch, caplog):
    """A failure after the first write must not leave a half-imported batch."""
    _reset(engine)
    from backend.management.cli import import_env_system_config
    from infrastructure.system_configuration.database import ConfigurationDatabase

    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE FUNCTION nexent.env_import_injected_failure() RETURNS trigger AS $$ "
                "BEGIN RAISE EXCEPTION 'injected import failure'; END; $$ LANGUAGE plpgsql"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER env_import_injected_failure "
                "BEFORE UPDATE ON nexent.sys_configuration_t "
                "FOR EACH ROW WHEN (NEW.configuration_key = 'MAX_USERS_PER_TENANT') "
                "EXECUTE FUNCTION nexent.env_import_injected_failure()"
            )
        )
    monkeypatch.setattr(
        import_env_system_config,
        "configuration_database",
        ConfigurationDatabase(session_factory=lambda: Session(engine)),
    )
    for key in MANAGED_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MAX_TENANT_COUNT", "500")
    try:
        with caplog.at_level("ERROR"):
            assert import_env_system_config.main() == 0
    finally:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "DROP TRIGGER IF EXISTS env_import_injected_failure "
                    "ON nexent.sys_configuration_t"
                )
            )
            connection.execute(
                text("DROP FUNCTION IF EXISTS nexent.env_import_injected_failure()")
            )

    with engine.connect() as connection:
        markers = connection.execute(
            text(
                "SELECT env_import_migrated FROM nexent.sys_configuration_t "
                "WHERE delete_flag = 'N'"
            )
        ).all()
    # Whatever the write order was, no key may stay written or marked migrated.
    assert markers and all(row[0] == "N" for row in markers)
    assert "will retry on the next start" in caplog.text
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "N",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_retired_and_non_scalar_keys_are_not_imported(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES (:key, '{\"tool_names\": []}'::jsonb, 'system', 'system', 'N')"
            ),
            {"key": RESOURCE_DENYLIST_KEY},
        )

    try:
        written = _run_import(
            engine, {"MAX_TENANT_COUNT": "500", RESOURCE_DENYLIST_KEY: "5"}
        )

        assert written == {"MAX_TENANT_COUNT": 500}
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT env_import_migrated, configuration_value "
                    "FROM nexent.sys_configuration_t "
                    "WHERE configuration_key = :key AND delete_flag = 'N'"
                ),
                {"key": RESOURCE_DENYLIST_KEY},
            ).one()
        # The non-scalar value keeps its structure and its own source.
        assert row == ("N", {"tool_names": []})
    finally:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM nexent.sys_configuration_t WHERE configuration_key = :key"),
                {"key": RESOURCE_DENYLIST_KEY},
            )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_environment_definitions_are_untouched(engine, monkeypatch):
    _reset(engine)
    for key in MANAGED_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MAX_TENANT_COUNT", "500")
    definitions = dict(os.environ)

    with Session(engine) as session:
        import_environment_values(session)
        session.commit()

    # Compare inside the same environment the import ran with, not after a restore.
    assert dict(os.environ) == definitions
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_concurrent_imports_migrate_each_key_once(engine):
    """Two starts racing on the same keys must not import twice."""
    _reset(engine)
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(2)
    previous = os.environ.get("MAX_TENANT_COUNT")
    # Both workers must observe the same environment; only the database may race.
    os.environ["MAX_TENANT_COUNT"] = "500"

    def run():
        barrier.wait(timeout=10)
        with Session(engine) as session:
            written = import_environment_values(session)
            session.commit()
        return written

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: run(), range(2)))
    finally:
        if previous is None:
            os.environ.pop("MAX_TENANT_COUNT", None)
        else:
            os.environ["MAX_TENANT_COUNT"] = previous

    # Exactly one run may write; the other observes the migrated marker.
    assert sorted(len(written) for written in results) == [0, 1]
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_ops_save_does_not_change_the_marker_column(engine):
    """Only the import may mark a key migrated."""
    _reset(engine)
    from infrastructure.system_configuration.repository import (
        SystemConfigurationRepository,
    )

    with Session(engine) as session:
        SystemConfigurationRepository().save_changes(
            session, {"MAX_TENANT_COUNT": 7}, actor="ops-user"
        )
        session.commit()

    # The key was never evaluated by the import, so the ops save must leave it N.
    assert _stored(engine, "MAX_TENANT_COUNT") == (7, "N")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_soft_deleted_key_keeps_its_marker_and_is_not_reimported(engine):
    """A key retired after its import keeps the migrated marker and its value."""
    _reset(engine)
    retired_key = "MAX_SKILL_UPLOAD_SIZE_MB"
    assert _run_import(engine, {retired_key: "77"}) == {retired_key: 77}

    with engine.begin() as connection:
        retired_id = connection.execute(
            text(
                "SELECT configuration_id FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key AND delete_flag = 'N'"
            ),
            {"key": retired_key},
        ).one()[0]
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET delete_flag = 'Y' "
                "WHERE configuration_id = :id"
            ),
            {"id": retired_id},
        )
    try:
        written = _run_import(engine, {retired_key: "99"})

        assert written == {}
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT delete_flag, env_import_migrated, configuration_value "
                    "FROM nexent.sys_configuration_t WHERE configuration_id = :id"
                ),
                {"id": retired_id},
            ).one()
        assert row == ("Y", "Y", 77)
    finally:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE nexent.sys_configuration_t SET delete_flag = 'N' "
                    "WHERE configuration_id = :id"
                ),
                {"id": retired_id},
            )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_soft_deleted_catalog_key_is_not_imported(engine):
    """A managed key retired by a later migration keeps its environment source."""
    _reset(engine)
    retired_key = "MAX_SKILL_UPLOAD_SIZE_MB"
    with engine.begin() as connection:
        retired_id = connection.execute(
            text(
                "SELECT configuration_id FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key AND delete_flag = 'N'"
            ),
            {"key": retired_key},
        ).one()[0]
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET delete_flag = 'Y' "
                "WHERE configuration_id = :id"
            ),
            {"id": retired_id},
        )
    try:
        written = _run_import(engine, {retired_key: "77", "MAX_TENANT_COUNT": "500"})

        assert written == {"MAX_TENANT_COUNT": 500}
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT delete_flag, env_import_migrated, configuration_value "
                    "FROM nexent.sys_configuration_t WHERE configuration_id = :id"
                ),
                {"id": retired_id},
            ).one()
        assert row == ("Y", "N", DEFAULT_CATALOG.defaults[retired_key])
    finally:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE nexent.sys_configuration_t SET delete_flag = 'N' "
                    "WHERE configuration_id = :id"
                ),
                {"id": retired_id},
            )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_marker_migration_is_idempotent_and_keeps_table_shape(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE nexent.sys_configuration_t "
                "DROP CONSTRAINT IF EXISTS ck_sys_configuration_env_import_migrated"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE nexent.sys_configuration_t "
                "DROP COLUMN IF EXISTS env_import_migrated"
            )
        )
    tables_before = _table_names(engine)
    columns_before = _column_names(engine)

    _apply_marker_migration()
    _apply_marker_migration()

    assert _table_names(engine) == tables_before
    assert set(_column_names(engine)) - set(columns_before) == {"env_import_migrated"}
    with engine.connect() as connection:
        column = connection.execute(
            text(
                "SELECT is_nullable, column_default FROM information_schema.columns "
                "WHERE table_schema = 'nexent' AND table_name = 'sys_configuration_t' "
                "  AND column_name = 'env_import_migrated'"
            )
        ).one()
        checks = connection.execute(
            text(
                "SELECT count(*) FROM pg_constraint "
                "WHERE conname = 'ck_sys_configuration_env_import_migrated' "
                "  AND conrelid = 'nexent.sys_configuration_t'::regclass"
            )
        ).scalar()
    assert column[0] == "NO"
    assert "'N'" in column[1]
    assert checks == 1
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "N",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_key_outside_the_catalog_does_not_block_the_import(engine):
    """A table key the running catalog does not manage must not fail the batch."""
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES ('FUTURE_BATCH_KEY', to_jsonb(5), 'system', 'system', 'N')"
            )
        )

    try:
        written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

        assert written == {"MAX_TENANT_COUNT": 500}
        assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")
        # The unmanaged key keeps its value and is left for its own change.
        assert _stored(engine, "FUTURE_BATCH_KEY") == (5, "N")
    finally:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM nexent.sys_configuration_t "
                    "WHERE configuration_key = 'FUTURE_BATCH_KEY'"
                )
            )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_imported_values_are_readable_through_the_shared_repository(engine):
    """Consumers must read the imported values, including a decimal timeout."""
    _reset(engine)
    from infrastructure.system_configuration.repository import (
        SystemConfigurationRepository,
    )

    written = _run_import(
        engine,
        {
            "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": "0.25",
            "MCP_REQUEST_TIMEOUT_SECONDS": "2.5",
            "LLM_INCLUDE_LOGPROBS": "true",
        },
    )

    assert written["RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS"] == 0.25
    with Session(engine) as session:
        snapshot = SystemConfigurationRepository().load_snapshot(session)
    assert snapshot.get("RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS") == 0.25
    assert snapshot.get("MCP_REQUEST_TIMEOUT_SECONDS") == 2.5
    assert snapshot.get("LLM_INCLUDE_LOGPROBS") is True


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_non_finite_and_wrong_kind_values_skip_only_their_own_key(engine):
    """NaN, infinity and a decimal for an integer key skip just that key."""
    for key, raw_value in (
        ("MCP_REQUEST_TIMEOUT_SECONDS", "nan"),
        ("MCP_REQUEST_TIMEOUT_SECONDS", "inf"),
        ("MAX_TENANT_COUNT", "1.5"),
        ("MAX_TENANT_COUNT", "-3"),
    ):
        _reset(engine)

        written = _run_import(engine, {"MAX_CONVERSATION_TURNS": "50", key: raw_value})

        assert written == {"MAX_CONVERSATION_TURNS": 50}
        assert _stored(engine, key) == (DEFAULT_CATALOG.defaults[key], "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_boolean_spellings_follow_the_historical_environment_semantics(engine):
    """Only 'true' enables the flag; a legacy spelling must not reject the batch."""
    for raw_value, expected in (
        ("true", True),
        ("TRUE", True),
        ("1", False),
        ("0", False),
        ("yes", False),
        ("on", False),
        ("maybe", False),
        ("FALSE", False),
        (" true ", False),
        ("true\n", False),
        ("TRUE ", False),
    ):
        _reset(engine)

        written = _run_import(
            engine, {"LLM_INCLUDE_LOGPROBS": raw_value, "MAX_TENANT_COUNT": "500"}
        )

        assert written == {"LLM_INCLUDE_LOGPROBS": expected, "MAX_TENANT_COUNT": 500}
        assert _stored(engine, "LLM_INCLUDE_LOGPROBS") == (expected, "Y")
        assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_maintains_the_shared_audit_fields(engine):
    """An imported key and a skipped key both keep correct audit fields."""
    _reset(engine)
    keys = ("MAX_TENANT_COUNT", "MAX_CONVERSATION_TURNS")
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t "
                "SET created_by = 'seed', "
                "    updated_by = CASE WHEN configuration_key = 'MAX_CONVERSATION_TURNS' "
                "                    THEN 'ops-user' ELSE 'system' END, "
                "    create_time = TIMESTAMP '2020-01-01 00:00:00', "
                "    update_time = TIMESTAMP '2020-01-01 00:00:00' "
                "WHERE configuration_key = ANY(:keys) AND delete_flag = 'N'"
            ),
            {"keys": list(keys)},
        )

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT configuration_key, created_by, create_time, updated_by, update_time "
                "FROM nexent.sys_configuration_t "
                "WHERE configuration_key = ANY(:keys) AND delete_flag = 'N'"
            ),
            {"keys": list(keys)},
        ).all()
    assert len(rows) == len(keys)
    for key, created_by, create_time, updated_by, update_time in rows:
        assert created_by == "seed"
        assert create_time == datetime(2020, 1, 1)
        assert update_time > datetime(2020, 1, 1)
        # Only an actually imported key may claim the system actor.
        assert updated_by == ("system" if key == "MAX_TENANT_COUNT" else "ops-user")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_migrated_marker_alone_blocks_reimport(engine):
    """The marker must gate the import even when every other seed sign still holds."""
    _reset(engine)
    with engine.begin() as connection:
        # A migrated row that still looks untouched: seed actor, equal timestamps
        # and the catalog default. Only the marker may stop this import.
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET env_import_migrated = 'Y' "
                "WHERE configuration_key = 'MAX_TENANT_COUNT' AND delete_flag = 'N'"
            )
        )

    written = _run_import(
        engine, {"MAX_TENANT_COUNT": "500", "MAX_CONVERSATION_TURNS": "50"}
    )

    assert written == {"MAX_CONVERSATION_TURNS": 50}
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_operator_owned_row_with_untouched_timestamps_is_not_imported(engine):
    """The seed actor must gate the import even when the timestamps still match."""
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET updated_by = 'ops-user' "
                "WHERE configuration_key = 'MAX_TENANT_COUNT' AND delete_flag = 'N'"
            )
        )

    written = _run_import(
        engine, {"MAX_TENANT_COUNT": "500", "MAX_CONVERSATION_TURNS": "50"}
    )

    assert written == {"MAX_CONVERSATION_TURNS": 50}
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_row_with_an_empty_updater_is_treated_as_seeded(engine):
    """An empty updater is still a seeded row, not a page-owned one."""
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET updated_by = '' "
                "WHERE configuration_key = 'MAX_TENANT_COUNT' AND delete_flag = 'N'"
            )
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert written == {"MAX_TENANT_COUNT": 500}
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_empty_environment_value_is_skipped_without_rejecting_the_batch(engine):
    """A blank definition means unset, exactly as the historical read treated it."""
    _reset(engine)

    written = _run_import(
        engine,
        {
            "MAX_TENANT_COUNT": "",
            "MAX_CONVERSATION_TURNS": "   ",
            "LLM_INCLUDE_LOGPROBS": "",
            "MAX_SKILLS_PER_TENANT": "2500",
        },
    )

    assert written == {"MAX_SKILLS_PER_TENANT": 2500}
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "Y",
    )
    assert _stored(engine, "MAX_CONVERSATION_TURNS") == (
        DEFAULT_CATALOG.defaults["MAX_CONVERSATION_TURNS"],
        "Y",
    )
    # A blank boolean is unset, not an explicit false: it must not be imported.
    assert _stored(engine, "LLM_INCLUDE_LOGPROBS") == (
        DEFAULT_CATALOG.defaults["LLM_INCLUDE_LOGPROBS"],
        "Y",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_value_write_failure_rolls_back_the_markers_too(engine, monkeypatch, caplog):
    """Marking keys in a separate transaction would survive a later value failure."""
    _reset(engine)
    from backend.management.cli import import_env_system_config
    from infrastructure.system_configuration.database import ConfigurationDatabase

    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE FUNCTION nexent.env_import_value_failure() RETURNS trigger AS $$ "
                "BEGIN RAISE EXCEPTION 'injected value write failure'; END; $$ LANGUAGE plpgsql"
            )
        )
        # Only a real value write fails, so a marker-only write would still commit.
        connection.execute(
            text(
                "CREATE TRIGGER env_import_value_failure "
                "BEFORE UPDATE ON nexent.sys_configuration_t "
                "FOR EACH ROW WHEN ("
                "  NEW.configuration_key = 'MAX_USERS_PER_TENANT' "
                "  AND NEW.configuration_value IS DISTINCT FROM OLD.configuration_value"
                ") EXECUTE FUNCTION nexent.env_import_value_failure()"
            )
        )
    monkeypatch.setattr(
        import_env_system_config,
        "configuration_database",
        ConfigurationDatabase(session_factory=lambda: Session(engine)),
    )
    for key in MANAGED_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MAX_TENANT_COUNT", "500")
    monkeypatch.setenv("MAX_USERS_PER_TENANT", "20000")
    try:
        with caplog.at_level("ERROR"):
            assert import_env_system_config.main() == 0
    finally:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "DROP TRIGGER IF EXISTS env_import_value_failure "
                    "ON nexent.sys_configuration_t"
                )
            )
            connection.execute(
                text("DROP FUNCTION IF EXISTS nexent.env_import_value_failure()")
            )

    with engine.connect() as connection:
        markers = connection.execute(
            text(
                "SELECT env_import_migrated FROM nexent.sys_configuration_t "
                "WHERE delete_flag = 'N'"
            )
        ).all()
    assert markers and all(row[0] == "N" for row in markers)
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "N",
    )
    assert "will retry on the next start" in caplog.text


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_stalled_database_does_not_hang_the_startup_command(engine):
    """A frozen database must not keep the launcher waiting for the statement timeout."""
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE FUNCTION nexent.env_import_stall() RETURNS trigger AS $$ "
                "BEGIN PERFORM pg_sleep(30); RETURN NEW; END; $$ LANGUAGE plpgsql"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER env_import_stall "
                "BEFORE UPDATE ON nexent.sys_configuration_t "
                "FOR EACH ROW WHEN (NEW.configuration_key = 'MAX_TENANT_COUNT') "
                "EXECUTE FUNCTION nexent.env_import_stall()"
            )
        )
    environment = _command_environment()
    environment["MAX_TENANT_COUNT"] = "500"
    program = (
        "import backend.management.cli.import_env_system_config as module\n"
        "module.IMPORT_DEADLINE_SECONDS = 1\n"
        "raise SystemExit(module.main())\n"
    )
    try:
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, "-c", program],
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        elapsed = time.monotonic() - started
    finally:
        _drop_stall_trigger()

    assert result.returncode == 0, result.stderr
    # The shared statement timeout is 15s, so only the deadline can exit this fast.
    assert elapsed < 8, result.stderr
    assert "exceeded its deadline" in result.stderr
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "N",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_startup_command_failure_log_hides_connection_secrets(engine):
    """An unreachable database must neither block startup nor print its password."""
    _reset(engine)
    environment = _command_environment()
    environment["POSTGRES_PORT"] = "1"
    environment["NEXENT_POSTGRES_PASSWORD"] = "s3cr3t-do-not-log"
    environment["MAX_TENANT_COUNT"] = "500"
    program = (
        "import backend.management.cli.import_env_system_config as module\n"
        "raise SystemExit(module.main())\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", program],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert "will retry on the next start" in result.stderr
    assert "s3cr3t-do-not-log" not in result.stdout + result.stderr
    assert _stored(engine, "MAX_TENANT_COUNT") == (
        DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"],
        "N",
    )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_launcher_imports_through_the_real_command(engine, tmp_path):
    """The real launcher must reach the real command and still start the service."""
    _reset(engine)
    launcher = tmp_path / "start-backend.sh"
    launcher.write_text(LAUNCHER.read_text(encoding="utf-8"), encoding="utf-8")
    order_log = tmp_path / "order.log"
    interpreters = tmp_path / "bin"
    interpreters.mkdir()
    # The migrations are already applied by the fixture; only their call is stubbed.
    _write_stub(
        tmp_path / "run-sql-migrations.sh",
        '#!/usr/bin/env bash\nprintf \'migrations:%s\\n\' "$1" >> "$ORDER_LOG"\n',
    )
    # A symlink would hide the virtual environment, so forward to the real one.
    _write_stub(interpreters / "python", f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n')
    _write_stub(
        interpreters / "nexent-app",
        '#!/usr/bin/env bash\nprintf \'app\\n\' >> "$ORDER_LOG"\n',
    )

    def launch(port=None):
        order_log.write_text("", encoding="utf-8")
        environment = _command_environment()
        for name in ("NEXENT_RUN_SQL_MIGRATIONS", "UMASK"):
            environment.pop(name, None)
        environment.update(
            {
                "NEXENT_SQL_STARTUP_MODE": "migrate",
                "ORDER_LOG": str(order_log),
                "MAX_TENANT_COUNT": "500",
                "PATH": f"{interpreters}{os.pathsep}{os.environ['PATH']}",
            }
        )
        if port is not None:
            environment["POSTGRES_PORT"] = port
        result = subprocess.run(
            ["bash", str(launcher), str(interpreters / "nexent-app")],
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )
        return result, order_log.read_text(encoding="utf-8").splitlines()

    result, order = launch()
    assert result.returncode == 0, result.stderr
    assert order == ["migrations:--migrate", "app"]
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")

    # An unreachable database must still hand over to the service.
    result, order = launch(port="1")
    assert result.returncode == 0, result.stderr
    assert order == ["migrations:--migrate", "app"]
    assert _stored(engine, "MAX_TENANT_COUNT") == (500, "Y")


def _write_stub(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _command_environment():
    """Build the environment the startup command reads in a real deployment."""
    settings = parse_dsn(DATABASE_URL)
    environment = dict(os.environ)
    for key in MANAGED_KEYS:
        environment.pop(key, None)
    environment.update(
        {
            "PYTHONPATH": os.pathsep.join((str(REPO_ROOT), str(REPO_ROOT / "backend"))),
            "POSTGRES_HOST": settings.get("host", "127.0.0.1"),
            "POSTGRES_PORT": str(settings.get("port", 5432)),
            "POSTGRES_USER": settings.get("user", "root"),
            "POSTGRES_DB": settings.get("dbname", "nexent"),
            "NEXENT_POSTGRES_PASSWORD": settings.get("password", ""),
        }
    )
    return environment


def _drop_stall_trigger():
    """Release the backend the deadline abandoned before dropping its trigger."""
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
            cursor.execute("SET lock_timeout = '10s'")
            cursor.execute(
                "DROP TRIGGER IF EXISTS env_import_stall ON nexent.sys_configuration_t"
            )
            cursor.execute("DROP FUNCTION IF EXISTS nexent.env_import_stall()")
    finally:
        connection.close()


def _admin_connection():
    connection = psycopg2.connect(**parse_dsn(DATABASE_URL))
    connection.autocommit = True
    return connection


def _apply_marker_migration():
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(MARKER_MIGRATION.read_text(encoding="utf-8"))
    finally:
        connection.close()


def _column_names(engine):
    with engine.connect() as connection:
        return sorted(
            row[0]
            for row in connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'nexent' AND table_name = 'sys_configuration_t'"
                )
            )
        )


def _table_names(engine):
    with engine.connect() as connection:
        return sorted(
            row[0]
            for row in connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'nexent'"
                )
            )
        )
