# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real PostgreSQL integration for the upgrade environment import."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psycopg2
import pytest
from psycopg2.extensions import parse_dsn
from infrastructure.system_configuration.catalog import DEFAULT_CATALOG
from infrastructure.system_configuration.env_import import (
    ENV_IMPORT_KEYS,
    import_environment_values,
)
from infrastructure.system_configuration.models import RESOURCE_DENYLIST_KEY
from infrastructure.system_configuration.repository import SystemConfigurationRepository
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

DATABASE_URL = os.environ["NEXENT_SYSTEM_CONFIG_TEST_DATABASE_URL"]
REPO_ROOT = Path(__file__).resolve().parents[3]
SQL_ROOT = REPO_ROOT / "deploy/sql"
MERGED = SQL_ROOT / "migrations" / "v2.9.0_merged_migrations.sql"
LAUNCHER = REPO_ROOT / "deploy/common" / "start-backend.sh"
# Apply the real deployment order so the configuration sections run against the
# schema they were written for.
MIGRATIONS = (SQL_ROOT / "init.sql",) + tuple(
    sorted((SQL_ROOT / "migrations").glob("*.sql"))
)
MANAGED_KEYS = ENV_IMPORT_KEYS
SEED_TIME = "2026-01-01 00:00:00"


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


def _sql_section(name):
    """Read one historical source section out of the consolidated bundle."""
    bundle = MERGED.read_text(encoding="utf-8")
    marker = f"-- Source migration: {name}"
    start = bundle.index(marker)
    end = bundle.find("-- Source migration: ", start + len(marker))
    block = bundle[start:] if end == -1 else bundle[start:end]
    return block.split("\n", 2)[2]


def _execute_sql(statement):
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(statement)
    finally:
        connection.close()


def _apply_configuration_migrations():
    """Run the sections that own the configuration table, in deployment order."""
    _execute_sql(_sql_section("v2.9.0_009_system_configuration.sql"))
    _execute_sql(_sql_section("v2.9.0_014_su_system_configuration.sql"))
    _execute_sql(_sql_section("v2.9.0_resource_denylist.sql"))


def _admin_connection():
    connection = psycopg2.connect(**parse_dsn(DATABASE_URL))
    connection.autocommit = True
    return connection


def _reset(engine):
    """Restore every managed key to an untouched SQL seed row."""
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = ANY(:keys)"
            ),
            {"keys": list(MANAGED_KEYS) + [RESOURCE_DENYLIST_KEY]},
        )
        for key, value in DEFAULT_CATALOG.defaults.items():
            connection.execute(
                text(
                    "INSERT INTO nexent.sys_configuration_t "
                    "(configuration_key, configuration_value, created_by, updated_by, "
                    "delete_flag, create_time, update_time) "
                    "VALUES (:key, CAST(:value AS jsonb), 'system', 'system', 'N', "
                    "CAST(:seed AS timestamp), CAST(:seed AS timestamp))"
                ),
                {"key": key, "value": json.dumps(value), "seed": SEED_TIME},
            )


def _drop_table(engine):
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS nexent.sys_configuration_t"))


def _row(engine, key):
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT configuration_value, created_by, updated_by, create_time, "
                "update_time, delete_flag "
                "FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key AND delete_flag = 'N'"
            ),
            {"key": key},
        ).first()


def _value(engine, key):
    row = _row(engine, key)
    return None if row is None else row[0]


def _values(engine):
    with engine.connect() as connection:
        return dict(
            connection.execute(
                text(
                    "SELECT configuration_key, configuration_value "
                    "FROM nexent.sys_configuration_t WHERE delete_flag = 'N'"
                )
            ).all()
        )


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


def _page_save(engine, key, value, actor="ops-user"):
    repository = SystemConfigurationRepository()
    with Session(engine) as session:
        repository.save_changes(session, {key: value}, actor=actor)
        session.commit()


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


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_batch_list_matches_the_managed_catalog():
    assert set(ENV_IMPORT_KEYS) == set(DEFAULT_CATALOG.defaults)
    assert "MAX_SUPER_ADMIN_COUNT" not in ENV_IMPORT_KEYS
    assert RESOURCE_DENYLIST_KEY not in ENV_IMPORT_KEYS


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_upgrade_imports_environment_values_over_sql_defaults(engine):
    _reset(engine)

    written = _run_import(
        engine, {"MAX_TENANT_COUNT": "500", "LLM_INCLUDE_LOGPROBS": "true"}
    )

    assert written["MAX_TENANT_COUNT"] == 500
    assert written["LLM_INCLUDE_LOGPROBS"] is True
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "LLM_INCLUDE_LOGPROBS") is True


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_unset_keys_are_written_with_the_catalog_default(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET configuration_value = to_jsonb(7) "
                "WHERE configuration_key = 'MAX_CONVERSATION_TURNS'"
            )
        )

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert _value(engine, "MAX_CONVERSATION_TURNS") == DEFAULT_CATALOG.defaults[
        "MAX_CONVERSATION_TURNS"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_blank_environment_value_is_treated_as_unset(engine, caplog):
    _reset(engine)

    with caplog.at_level("WARNING"):
        written = _run_import(
            engine, {"MAX_TENANT_COUNT": "   ", "LLM_INCLUDE_LOGPROBS": ""}
        )

    assert written["MAX_TENANT_COUNT"] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert written["LLM_INCLUDE_LOGPROBS"] is False
    # A blank definition is unset, not a malformed value, so it must stay silent.
    assert caplog.text == ""


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_value_wins_over_environment_value(engine):
    _reset(engine)
    _page_save(engine, "MAX_TENANT_COUNT", 300)

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == 300
    assert _row(engine, "MAX_TENANT_COUNT")[2] == "ops-user"


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_save_back_to_the_default_still_wins_over_the_environment(engine):
    """A page save that restores the default must still block the environment."""
    _reset(engine)
    for value in (300, DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]):
        _page_save(engine, "MAX_TENANT_COUNT", value)

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_save_by_an_operator_named_system_still_wins(engine):
    """The seed judgement must not be forgeable by an operator id."""
    _reset(engine)
    for value in (555, DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]):
        _page_save(engine, "MAX_TENANT_COUNT", value, actor="system")

    written = _run_import(engine, {"MAX_TENANT_COUNT": "321"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_operator_owned_row_with_untouched_timestamps_is_not_imported(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET updated_by = 'ops-user' "
                "WHERE configuration_key = 'MAX_TENANT_COUNT'"
            )
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_row_with_an_empty_updater_is_treated_as_seeded(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET updated_by = '' "
                "WHERE configuration_key = 'MAX_TENANT_COUNT'"
            )
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert written["MAX_TENANT_COUNT"] == 500
    assert _value(engine, "MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_owned_key_with_an_invalid_environment_value_is_never_read(engine, caplog):
    _reset(engine)
    _page_save(engine, "MAX_TENANT_COUNT", 300)

    with caplog.at_level("WARNING"):
        written = _run_import(
            engine, {"MAX_TENANT_COUNT": "not-an-integer", "MAX_USERS_PER_TENANT": "20"}
        )

    assert "MAX_TENANT_COUNT" not in written
    assert written["MAX_USERS_PER_TENANT"] == 20
    assert "MAX_TENANT_COUNT" not in caplog.text


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_imported_rows_carry_a_later_update_time(engine):
    """The timestamp gap is the whole idempotency marker."""
    _reset(engine)

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    for key in MANAGED_KEYS:
        row = _row(engine, key)
        assert row[4] > row[3], key
        assert row[2] == "system", key


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_second_import_writes_nothing(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert _run_import(engine, {"MAX_TENANT_COUNT": "900"}) == {}
    assert _value(engine, "MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_later_environment_edit_does_not_overwrite_an_imported_value(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})
    _page_save(engine, "MAX_TENANT_COUNT", 300)

    assert _run_import(engine, {"MAX_TENANT_COUNT": "900"}) == {}
    assert _value(engine, "MAX_TENANT_COUNT") == 300


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_does_not_change_create_time(engine):
    _reset(engine)
    before = _row(engine, "MAX_TENANT_COUNT")[3]

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert _row(engine, "MAX_TENANT_COUNT")[3] == before


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_key_missing_from_the_table_is_inserted_from_the_environment(engine):
    """A later batch adds keys the running table does not hold yet."""
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = 'MAX_SKILL_UPLOAD_SIZE_MB'"
            )
        )

    written = _run_import(engine, {"MAX_SKILL_UPLOAD_SIZE_MB": "25"})

    assert written["MAX_SKILL_UPLOAD_SIZE_MB"] == 25
    row = _row(engine, "MAX_SKILL_UPLOAD_SIZE_MB")
    assert row[0] == 25
    assert row[1] == "system"
    assert row[4] > row[3]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_next_batch_key_is_imported_without_touching_the_first_batch(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})
    _page_save(engine, "MAX_USERS_PER_TENANT", 4242)
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = 'MAX_SKILLS_PER_TENANT'"
            )
        )

    written = _run_import(
        engine,
        {
            "MAX_TENANT_COUNT": "900",
            "MAX_USERS_PER_TENANT": "900",
            "MAX_SKILLS_PER_TENANT": "2500",
        },
    )

    assert written == {"MAX_SKILLS_PER_TENANT": 2500}
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "MAX_USERS_PER_TENANT") == 4242
    assert _value(engine, "MAX_SKILLS_PER_TENANT") == 2500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_next_batch_key_without_environment_gets_the_default(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = 'MAX_SKILLS_PER_TENANT'"
            )
        )

    written = _run_import(engine, {})

    assert written["MAX_SKILLS_PER_TENANT"] == DEFAULT_CATALOG.defaults[
        "MAX_SKILLS_PER_TENANT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_invalid_environment_value_falls_back_to_the_default(engine, caplog):
    _reset(engine)

    with caplog.at_level("WARNING"):
        written = _run_import(
            engine, {"MAX_TENANT_COUNT": "0", "MAX_USERS_PER_TENANT": "20"}
        )

    assert written["MAX_TENANT_COUNT"] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert written["MAX_USERS_PER_TENANT"] == 20
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]
    assert "MAX_TENANT_COUNT" in caplog.text


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_non_finite_and_wrong_kind_values_fall_back_to_the_default(engine):
    _reset(engine)

    written = _run_import(
        engine,
        {
            "MCP_REQUEST_TIMEOUT_SECONDS": "nan",
            "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS": "inf",
            "MAX_TENANT_COUNT": "1.5",
            "MAX_USERS_PER_TENANT": "20",
        },
    )

    for key in (
        "MCP_REQUEST_TIMEOUT_SECONDS",
        "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS",
        "MAX_TENANT_COUNT",
    ):
        assert written[key] == DEFAULT_CATALOG.defaults[key]
    assert written["MAX_USERS_PER_TENANT"] == 20


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_wholly_invalid_environment_writes_the_defaults(engine):
    _reset(engine)

    written = _run_import(
        engine, {"MAX_TENANT_COUNT": "bad", "MCP_REQUEST_TIMEOUT_SECONDS": "nan"}
    )

    assert written == dict(DEFAULT_CATALOG.defaults)
    assert _values(engine) == dict(DEFAULT_CATALOG.defaults)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_retired_and_non_scalar_keys_are_not_imported(engine):
    _reset(engine)
    denylist = {"tool_names": ["blocked-resource"]}
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES (:key, CAST(:value AS jsonb), 'system', 'system', 'N')"
            ),
            {"key": RESOURCE_DENYLIST_KEY, "value": json.dumps(denylist)},
        )
    previous = os.environ.get("MAX_SUPER_ADMIN_COUNT")
    os.environ["MAX_SUPER_ADMIN_COUNT"] = "7"
    try:
        written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})
    finally:
        if previous is None:
            os.environ.pop("MAX_SUPER_ADMIN_COUNT", None)
        else:
            os.environ["MAX_SUPER_ADMIN_COUNT"] = previous

    assert "MAX_SUPER_ADMIN_COUNT" not in written
    assert RESOURCE_DENYLIST_KEY not in written
    assert _row(engine, "MAX_SUPER_ADMIN_COUNT") is None
    with engine.connect() as connection:
        stored = connection.execute(
            text(
                "SELECT configuration_value FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key"
            ),
            {"key": RESOURCE_DENYLIST_KEY},
        ).scalar_one()
    assert stored == denylist


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_soft_deleted_catalog_key_is_not_resurrected(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET delete_flag = 'Y' "
                "WHERE configuration_key = 'MAX_SKILL_UPLOAD_SIZE_MB'"
            )
        )

    written = _run_import(engine, {"MAX_SKILL_UPLOAD_SIZE_MB": "25"})

    assert "MAX_SKILL_UPLOAD_SIZE_MB" not in written
    assert _row(engine, "MAX_SKILL_UPLOAD_SIZE_MB") is None


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_key_outside_the_catalog_does_not_block_the_import(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES ('FUTURE_BATCH_KEY', to_jsonb(5), 'system', 'system', 'N')"
            )
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500", "FUTURE_BATCH_KEY": "9"})

    assert "FUTURE_BATCH_KEY" not in written
    assert _value(engine, "FUTURE_BATCH_KEY") == 5
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = 'FUTURE_BATCH_KEY'"
            )
        )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_fresh_install_creates_the_table_and_writes_the_defaults(engine):
    _drop_table(engine)
    try:
        written = _run_import(engine, {})

        assert written == dict(DEFAULT_CATALOG.defaults)
        assert _values(engine) == dict(DEFAULT_CATALOG.defaults)
    finally:
        _apply_configuration_migrations()


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_fresh_install_imports_the_environment_before_the_sql_seed(engine):
    _drop_table(engine)
    try:
        _run_import(
            engine, {"MAX_TENANT_COUNT": "500", "MAX_CONVERSATION_TURNS": "300"}
        )
        _apply_configuration_migrations()

        assert _value(engine, "MAX_TENANT_COUNT") == 500
        assert _value(engine, "MAX_CONVERSATION_TURNS") == 300
        assert _value(engine, "MAX_USERS_PER_TENANT") == DEFAULT_CATALOG.defaults[
            "MAX_USERS_PER_TENANT"
        ]
        assert _row(engine, "MAX_SUPER_ADMIN_COUNT") is None
    finally:
        _apply_configuration_migrations()


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_code_created_table_matches_the_migration_shape(engine):
    """The import owns the DDL on a fresh install, so the shapes must be identical."""
    _drop_table(engine)
    try:
        _run_import(engine, {})
        _apply_configuration_migrations()
        from_code = _table_shape()
        _drop_table(engine)
        _apply_configuration_migrations()
        from_sql = _table_shape()

        assert from_code == from_sql
    finally:
        _apply_configuration_migrations()


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_environment_definitions_are_untouched(engine, monkeypatch):
    _reset(engine)
    monkeypatch.setenv("MAX_TENANT_COUNT", "500")
    before = {key: os.environ.get(key) for key in MANAGED_KEYS}

    with Session(engine) as session:
        import_environment_values(session)
        session.commit()

    assert {key: os.environ.get(key) for key in MANAGED_KEYS} == before


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_concurrent_imports_write_each_key_once(engine):
    _reset(engine)
    results = []
    barrier = threading.Barrier(2)
    previous = os.environ.get("MAX_TENANT_COUNT")
    os.environ["MAX_TENANT_COUNT"] = "500"

    def worker():
        barrier.wait()
        with Session(engine) as session:
            written = import_environment_values(session)
            session.commit()
        results.append(written)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
    finally:
        if previous is None:
            os.environ.pop("MAX_TENANT_COUNT", None)
        else:
            os.environ["MAX_TENANT_COUNT"] = previous

    assert sorted(len(item) for item in results) == [0, len(MANAGED_KEYS)]
    assert _value(engine, "MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_sql_seed_after_the_import_keeps_the_imported_values(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    _apply_configuration_migrations()

    assert _value(engine, "MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_repeated_migration_after_the_import_keeps_the_values(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    _apply_configuration_migrations()
    _apply_configuration_migrations()

    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert len(_values(engine)) == len(MANAGED_KEYS)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_ops_save_after_the_import_survives_the_next_start(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})
    _page_save(engine, "MAX_TENANT_COUNT", 300)

    _apply_configuration_migrations()
    assert _run_import(engine, {"MAX_TENANT_COUNT": "900"}) == {}

    assert _value(engine, "MAX_TENANT_COUNT") == 300


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_imported_values_are_readable_through_the_shared_repository(engine):
    _reset(engine)
    _run_import(
        engine,
        {
            "MCP_REQUEST_TIMEOUT_SECONDS": "2.5",
            "LLM_INCLUDE_LOGPROBS": "true",
            "MAX_TENANT_COUNT": "500",
        },
    )

    repository = SystemConfigurationRepository()
    with Session(engine) as session:
        snapshot = repository.load_snapshot(session)

    assert snapshot.get("MCP_REQUEST_TIMEOUT_SECONDS") == 2.5
    assert snapshot.get("LLM_INCLUDE_LOGPROBS") is True
    assert snapshot.get("MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_boolean_spellings_follow_the_historical_environment_semantics(engine):
    for raw_value, expected in (
        ("true", True),
        ("TRUE", True),
        ("True", True),
        ("1", False),
        ("0", False),
        ("yes", False),
        ("on", False),
        ("maybe", False),
        ("FALSE", False),
    ):
        _reset(engine)

        written = _run_import(
            engine, {"LLM_INCLUDE_LOGPROBS": raw_value, "MAX_TENANT_COUNT": "500"}
        )

        assert written["LLM_INCLUDE_LOGPROBS"] is expected, raw_value
        assert written["MAX_TENANT_COUNT"] == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_maintains_the_shared_audit_fields(engine):
    _reset(engine)
    _page_save(engine, "MAX_USERS_PER_TENANT", 4242)
    created = _row(engine, "MAX_TENANT_COUNT")[3]

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    imported = _row(engine, "MAX_TENANT_COUNT")
    assert imported[1] == "system"
    assert imported[2] == "system"
    assert imported[5] == "N"
    assert imported[3] == created
    skipped = _row(engine, "MAX_USERS_PER_TENANT")
    assert skipped[0] == 4242
    assert skipped[2] == "ops-user"


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_command_commits_the_imported_values(engine):
    _reset(engine)
    environment = _command_environment()
    environment["MAX_TENANT_COUNT"] = "500"

    result = _run_command(environment)

    assert result.returncode == 0, result.stderr
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert f"{len(MANAGED_KEYS)} values written" in result.stderr


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_invalid_environment_value_keeps_the_startup_command_successful(
    engine, monkeypatch, caplog
):
    """A bad environment value falls back to its own default, not a failed import."""
    _reset(engine)
    from deploy.common.bootstrap import import_env_system_config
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

    assert "Ignoring the environment value of MAX_CONVERSATION_TURNS" in caplog.text
    assert "will retry on the next start" not in caplog.text
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "MAX_CONVERSATION_TURNS") == DEFAULT_CATALOG.defaults[
        "MAX_CONVERSATION_TURNS"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_mid_write_database_failure_rolls_back_the_whole_batch(engine):
    _reset(engine)
    _create_trigger(
        "env_import_reject",
        "BEGIN RAISE EXCEPTION 'rejected by the test'; END;",
        "MAX_USERS_PER_TENANT",
    )
    environment = _command_environment()
    environment["MAX_TENANT_COUNT"] = "500"
    try:
        result = _run_command(environment)
    finally:
        _drop_trigger("env_import_reject")

    assert result.returncode == 0, result.stderr
    assert "will retry on the next start" in result.stderr
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]
    row = _row(engine, "MAX_TENANT_COUNT")
    assert row[4] == row[3]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_stalled_database_does_not_hang_the_startup_command(engine):
    """A frozen database must not keep the launcher waiting for the statement timeout."""
    _reset(engine)
    _create_trigger(
        "env_import_stall", "BEGIN PERFORM pg_sleep(30); RETURN NEW; END;", "MAX_TENANT_COUNT"
    )
    environment = _command_environment()
    environment["MAX_TENANT_COUNT"] = "500"
    program = (
        "import deploy.common.bootstrap.import_env_system_config as module\n"
        "module.DATABASE_WAIT_TIMEOUT_SECONDS = 0\n"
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
        _drop_trigger("env_import_stall")

    assert result.returncode == 0, result.stderr
    # The shared statement timeout is 15s, so only the deadline can exit this fast.
    assert elapsed < 8, result.stderr
    assert "exceeded its deadline" in result.stderr
    row = _row(engine, "MAX_TENANT_COUNT")
    assert row[0] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert row[4] == row[3]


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
        "import deploy.common.bootstrap.import_env_system_config as module\n"
        "module.DATABASE_WAIT_TIMEOUT_SECONDS = 1\n"
        "raise SystemExit(module.main())\n"
    )

    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-c", program],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )
    elapsed = time.monotonic() - started

    assert result.returncode == 0, result.stderr
    assert "will retry on the next start" in result.stderr
    assert "s3cr3t-do-not-log" not in result.stdout + result.stderr
    # The command owns the readiness probe now, so it must retry before giving up.
    assert elapsed >= 2, result.stderr
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_launcher_imports_before_the_migrations(engine, tmp_path):
    """The real launcher must reach the real command before the SQL runner."""
    _reset(engine)
    launcher = tmp_path / "start-backend.sh"
    launcher.write_text(LAUNCHER.read_text(encoding="utf-8"), encoding="utf-8")
    order_log = tmp_path / "order.log"
    interpreters = tmp_path / "bin"
    interpreters.mkdir()
    _write_stub(
        tmp_path / "run-sql-migrations.sh",
        '#!/usr/bin/env bash\nprintf \'migrations:%s\\n\' "$1" >> "$ORDER_LOG"\n',
    )
    # A symlink would hide the virtual environment, so forward to the real one.
    _write_stub(
        interpreters / "python",
        '#!/usr/bin/env bash\nprintf \'import\\n\' >> "$ORDER_LOG"\n'
        f'exec "{sys.executable}" "$@"\n',
    )
    _write_stub(
        interpreters / "nexent-app",
        '#!/usr/bin/env bash\nprintf \'app\\n\' >> "$ORDER_LOG"\n',
    )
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

    result = subprocess.run(
        ["bash", str(launcher), str(interpreters / "nexent-app")],
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert order_log.read_text(encoding="utf-8").splitlines() == [
        "import",
        "migrations:--migrate",
        "app",
    ]
    assert _value(engine, "MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_launcher_continues_when_the_import_command_fails(engine, tmp_path):
    _reset(engine)
    launcher = tmp_path / "start-backend.sh"
    launcher.write_text(LAUNCHER.read_text(encoding="utf-8"), encoding="utf-8")
    order_log = tmp_path / "order.log"
    interpreters = tmp_path / "bin"
    interpreters.mkdir()
    _write_stub(
        tmp_path / "run-sql-migrations.sh",
        '#!/usr/bin/env bash\nprintf \'migrations:%s\\n\' "$1" >> "$ORDER_LOG"\n',
    )
    _write_stub(
        interpreters / "python",
        '#!/usr/bin/env bash\nprintf \'import\\n\' >> "$ORDER_LOG"\nexit 23\n',
    )
    _write_stub(
        interpreters / "nexent-app",
        '#!/usr/bin/env bash\nprintf \'app\\n\' >> "$ORDER_LOG"\n',
    )
    order_log.write_text("", encoding="utf-8")
    environment = _command_environment()
    for name in ("NEXENT_RUN_SQL_MIGRATIONS", "UMASK"):
        environment.pop(name, None)
    environment.update(
        {
            "NEXENT_SQL_STARTUP_MODE": "migrate",
            "ORDER_LOG": str(order_log),
            "PATH": f"{interpreters}{os.pathsep}{os.environ['PATH']}",
        }
    )

    result = subprocess.run(
        ["bash", str(launcher), str(interpreters / "nexent-app")],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert order_log.read_text(encoding="utf-8").splitlines() == [
        "import",
        "migrations:--migrate",
        "app",
    ]
    assert "environment import failed" in result.stderr


def _run_command(environment, program=None):
    program = program or (
        "import deploy.common.bootstrap.import_env_system_config as module\n"
        "raise SystemExit(module.main())\n"
    )
    return subprocess.run(
        [sys.executable, "-c", program],
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _create_trigger(name, body, key):
    _execute_sql(
        f"CREATE FUNCTION nexent.{name}() RETURNS trigger AS $$ {body} $$ LANGUAGE plpgsql"
    )
    _execute_sql(
        f"CREATE TRIGGER {name} BEFORE UPDATE ON nexent.sys_configuration_t "
        f"FOR EACH ROW WHEN (NEW.configuration_key = '{key}') "
        f"EXECUTE FUNCTION nexent.{name}()"
    )


def _drop_trigger(name):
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
                f"DROP TRIGGER IF EXISTS {name} ON nexent.sys_configuration_t"
            )
            cursor.execute(f"DROP FUNCTION IF EXISTS nexent.{name}()")
    finally:
        connection.close()


def _table_shape():
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT column_name, data_type, is_nullable, column_default "
                "FROM information_schema.columns "
                "WHERE table_schema = 'nexent' AND table_name = 'sys_configuration_t' "
                "ORDER BY column_name"
            )
            columns = cursor.fetchall()
            cursor.execute(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'nexent.sys_configuration_t'::regclass ORDER BY conname"
            )
            constraints = cursor.fetchall()
    finally:
        connection.close()
    return columns, constraints
