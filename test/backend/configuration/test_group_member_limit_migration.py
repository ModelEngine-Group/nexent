# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The seeds of the system configuration keys that were added after the v2.9.0 bundle.

A configuration snapshot is validated against the whole catalog. A key that
the code expects but that has no active row in the table therefore stops every
service from loading its configuration after an upgrade, which is why each
new key ships with a migration that seeds its default.
"""
import os
import re
from pathlib import Path

import pytest

from contracts.system.settings_catalog import DEFAULT_CATALOG, ConfigurationValidationError
from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS
from test.backend.configuration.test_migration import (
    BATCH2_MIGRATION,
    LATER_SEEDS,
    SEED_ROW,
    _migration,
)


def _migration_sql(path):
    """Read the original SQL section from the v2.10 release bundle."""
    text = path.with_name("v2.10.0_merged_migrations.sql").read_text(encoding="utf-8")
    marker = f"-- Source migration: {path.name}\n"
    section = text.split(marker, 1)[1].split("-- Source migration: ", 1)[0]
    return section.split("\n", 1)[1]


MIGRATIONS = Path(__file__).resolve().parents[3] / "deploy/sql/migrations"
MEMBER_LIMIT_MIGRATION = MIGRATIONS / LATER_SEEDS["MAX_GROUP_MEMBERS"]
BATCH2_MIGRATION_PATH = MIGRATIONS / BATCH2_MIGRATION
KEY = "MAX_GROUP_MEMBERS"
RETIRED_KEY = "MAX_SUPER_ADMIN_COUNT"
_RETIRED_KEY = (
    "UPDATE nexent.sys_configuration_t SET delete_flag = 'Y' "
    f"WHERE configuration_key = '{RETIRED_KEY}';"
)
_GROUP_TABLES_SQL = """
CREATE TABLE nexent.tenant_group_info_t (
    group_id INTEGER PRIMARY KEY,
    tenant_id VARCHAR(100),
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
CREATE TABLE nexent.tenant_group_user_t (
    group_id INTEGER,
    user_id VARCHAR(100),
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
"""


def _seeds(sql):
    return dict(re.findall(SEED_ROW, sql))


def _migration_text():
    return _migration_sql(MEMBER_LIMIT_MIGRATION)


def test_every_catalog_key_is_seeded_by_the_bundle_or_a_later_migration():
    """The bundle and the later migrations together seed exactly the catalog (and the retired key)."""
    later = {}
    for key, file in LATER_SEEDS.items():
        later.update(_seeds(_migration_sql(MIGRATIONS / file)))

    assert set({**_seeds(_migration()), **later}) == set(EXPECTED_DEFAULTS) | {RETIRED_KEY}


def test_member_limit_migration_seeds_the_catalog_default_once():
    """The seeded value is the catalog default, and an existing active row is left alone."""
    text = _migration_text()

    assert _seeds(text) == {KEY: str(DEFAULT_CATALOG.definition(KEY).default)}
    insert = text[text.index("INSERT INTO nexent.sys_configuration_t"):]
    assert "WHERE NOT EXISTS" in insert
    assert "existing.configuration_key = seed.configuration_key" in insert
    assert "AND existing.delete_flag = 'N'" in insert


def test_member_limit_migration_seeds_under_the_writer_lock_in_one_transaction():
    """The advisory lock is the one every writer of the table takes, and it spans the insert."""
    text = _migration_text()

    assert "pg_advisory_xact_lock(hashtext('nexent_system_configuration'))" in text
    assert text.count("BEGIN;") == 1
    assert text.count("COMMIT;") == 1
    assert text.index("BEGIN;") < text.index("pg_advisory_xact_lock") < text.index("INSERT INTO") < text.index("COMMIT;")


@pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="set RUN_POSTGRES_INTEGRATION=1 with local PostgreSQL env",
)
def test_member_limit_seed_on_postgresql():
    """Run the bundle and then the new migration on a real server.

    Before the new migration the table holds every earlier key but the member
    limit, and no snapshot can be built from it. Afterwards the snapshot is complete,
    a second run adds no duplicate row, a saved value survives, and a
    soft-deleted row is replaced by a new active one.
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from infrastructure.system_configuration.repository import SystemConfigurationRepository
    from test.backend.database.postgres_scratch import scratch_database

    def apply(engine, sql):
        # The runner hands each file to psql, which executes it as one text
        # outside a transaction unless the file opens one itself. A raw
        # cursor does the same and, unlike a parameterised execute, leaves the
        # "%I" of the bundle's format() call alone.
        connection = engine.raw_connection()
        try:
            connection.cursor().execute(sql)
        finally:
            connection.close()

    def load(engine):
        with Session(engine) as session:
            return SystemConfigurationRepository().load_snapshot(session)

    def rows(engine, sql, **params):
        with engine.connect() as connection:
            return connection.execute(text(sql), params).all()

    with scratch_database("nexent_config_seed") as settings:
        engine = create_engine("postgresql+psycopg2://", connect_args=settings, isolation_level="AUTOCOMMIT")
        try:
            # deploy/sql/init.sql creates the schema before any version migration runs.
            apply(engine, "CREATE SCHEMA nexent;")
            apply(engine, _migration())
            apply(engine, _GROUP_TABLES_SQL)
            # The bundle later retires the super-administrator key with an
            # UPDATE like this one; its section is not replayed because the
            # rest of it rewrites role permissions of other tables.
            apply(engine, _RETIRED_KEY)
            with pytest.raises(ConfigurationValidationError, match="Missing required configuration keys"):
                load(engine)

            apply(engine, _migration_text())
            apply(engine, _migration_sql(BATCH2_MIGRATION_PATH))
            snapshot = load(engine)
            assert snapshot.get(KEY) == 1000
            assert snapshot.to_dict() == EXPECTED_DEFAULTS

            apply(engine, _migration_text())
            assert rows(
                engine,
                "SELECT count(*) FROM nexent.sys_configuration_t WHERE configuration_key = :key AND delete_flag = 'N'",
                key=KEY,
            ) == [(1,)]

            with engine.connect() as connection:
                connection.execute(
                    text(
                        "UPDATE nexent.sys_configuration_t SET configuration_value = '2500'::jsonb "
                        "WHERE configuration_key = :key AND delete_flag = 'N'"
                    ),
                    {"key": KEY},
                )
            apply(engine, _migration_text())
            assert load(engine).get(KEY) == 2500

            with engine.connect() as connection:
                connection.execute(
                    text(
                        "UPDATE nexent.sys_configuration_t SET delete_flag = 'Y' "
                        "WHERE configuration_key = :key AND delete_flag = 'N'"
                    ),
                    {"key": KEY},
                )
            with pytest.raises(ConfigurationValidationError, match="Missing required configuration keys"):
                load(engine)
            apply(engine, _migration_text())
            assert load(engine).get(KEY) == 1000
        finally:
            engine.dispose()


@pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="set RUN_POSTGRES_INTEGRATION=1 with local PostgreSQL env",
)
def test_batch_two_seed_on_postgresql():
    """Seed all batch-two keys once without overwriting active saved values."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from infrastructure.system_configuration.repository import SystemConfigurationRepository
    from test.backend.database.postgres_scratch import scratch_database

    batch_keys = set(LATER_SEEDS) - {"MAX_GROUP_MEMBERS"}
    key = "A2A_" "AGENT_INVOCATION_TIMEOUT_SECONDS"
    assert len(batch_keys) == 19

    def apply(engine, sql):
        connection = engine.raw_connection()
        try:
            connection.cursor().execute(sql)
        finally:
            connection.close()

    def load(engine):
        with Session(engine) as session:
            return SystemConfigurationRepository().load_snapshot(session)

    def count(engine):
        with engine.connect() as connection:
            return connection.execute(
                text(
                    "SELECT count(*), count(DISTINCT configuration_key) "
                    "FROM nexent.sys_configuration_t WHERE delete_flag = 'N'"
                )
            ).one()

    with scratch_database("nexent_config_batch2_seed") as settings:
        engine = create_engine(
            "postgresql+psycopg2://",
            connect_args=settings,
            isolation_level="AUTOCOMMIT",
        )
        try:
            apply(engine, "CREATE SCHEMA nexent;")
            apply(engine, _migration())
            apply(engine, _RETIRED_KEY)
            apply(engine, _GROUP_TABLES_SQL)
            apply(engine, _migration_text())

            with pytest.raises(
                ConfigurationValidationError, match="Missing required configuration keys"
            ):
                load(engine)

            apply(engine, _migration_sql(BATCH2_MIGRATION_PATH))
            snapshot = load(engine)
            assert snapshot.to_dict() == EXPECTED_DEFAULTS
            assert count(engine) == (38, 38)

            apply(engine, _migration_sql(BATCH2_MIGRATION_PATH))
            assert count(engine) == (38, 38)

            with engine.connect() as connection:
                connection.execute(
                    text(
                        "UPDATE nexent.sys_configuration_t "
                        "SET configuration_value = '1800'::jsonb "
                        "WHERE configuration_key = :key AND delete_flag = 'N'"
                    ),
                    {"key": key},
                )
            apply(engine, _migration_sql(BATCH2_MIGRATION_PATH))
            assert load(engine).get(key) == 1800.0

            with engine.connect() as connection:
                connection.execute(
                    text(
                        "UPDATE nexent.sys_configuration_t SET delete_flag = 'Y' "
                        "WHERE configuration_key = :key AND delete_flag = 'N'"
                    ),
                    {"key": key},
                )
            with pytest.raises(
                ConfigurationValidationError, match="Missing required configuration keys"
            ):
                load(engine)
            apply(engine, _migration_sql(BATCH2_MIGRATION_PATH))
            with pytest.raises(
                ConfigurationValidationError, match="Missing required configuration keys"
            ):
                load(engine)
            assert count(engine) == (37, 37)
            with engine.connect() as connection:
                stored = connection.execute(
                    text(
                        "SELECT configuration_value, delete_flag "
                        "FROM nexent.sys_configuration_t "
                        "WHERE configuration_key = :key AND delete_flag = 'Y'"
                    ),
                    {"key": key},
                ).one()
            assert float(stored[0]) == 1800.0
            assert stored[1] == "Y"
        finally:
            engine.dispose()
