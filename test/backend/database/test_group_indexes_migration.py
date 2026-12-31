# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The group index migration declares the indexes of the hierarchy and membership lookups and is repeatable."""
import os
import re
from pathlib import Path

import pytest


def _migration_sql(path):
    """Read the original SQL section from the v2.10 release bundle."""
    text = path.with_name("v2.10.0_merged_migrations.sql").read_text(encoding="utf-8")
    marker = f"-- Source migration: {path.name}\n"
    section = text.split(marker, 1)[1].split("-- Source migration: ", 1)[0]
    return section.split("\n", 1)[1]


ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "deploy/sql/migrations/v2.9.1_022_group_hierarchy_and_members.sql"

# Index name -> (table, column expression). Every index covers active rows only.
EXPECTED_INDEXES = {
    "idx_tenant_group_info_tenant_active": ("nexent.tenant_group_info_t", "tenant_id"),
    "idx_tenant_group_info_parent_active": ("nexent.tenant_group_info_t", "parent_group_id"),
    "idx_tenant_group_info_path_active": ("nexent.tenant_group_info_t", "group_path varchar_pattern_ops"),
    "idx_tenant_group_user_group_active": ("nexent.tenant_group_user_t", "group_id"),
    "idx_tenant_group_user_user_active": ("nexent.tenant_group_user_t", "user_id"),
}

INDEX_DDL = re.compile(
    r"CREATE INDEX IF NOT EXISTS (\w+)\s+ON ([\w.]+) \(([^)]+)\)\s+WHERE (delete_flag = 'N');",
    re.MULTILINE,
)


def _declared_indexes(sql):
    """Map each declared index to its table, column expression and partial predicate."""
    return {
        name: (table, columns.strip(), predicate)
        for name, table, columns, predicate in INDEX_DDL.findall(sql)
    }


def test_group_index_migration_declares_every_lookup_index():
    """Each index named below is declared once, on the right table and column."""
    sql = _migration_sql(MIGRATION)

    assert _declared_indexes(sql) == {
        name: (table, columns, "delete_flag = 'N'") for name, (table, columns) in EXPECTED_INDEXES.items()
    }
    # No other index is created, in particular no unique index: business
    # uniqueness is enforced by the service, not by the database.
    assert sql.count("CREATE INDEX") == len(EXPECTED_INDEXES)
    assert "UNIQUE INDEX" not in sql.upper()


def test_group_index_migration_touches_no_existing_row():
    """The index statements only add indexes; they change no column and write no data."""
    sql = _migration_sql(MIGRATION)
    statements = "\n".join(
        line for line in sql.splitlines()
        if not line.lstrip().startswith("--")
    )
    # The merged file also carries the hierarchy columns and the member-limit
    # seed; only the index statements are asserted here.
    index_section = statements[statements.index("CREATE INDEX"):]

    for keyword in ("ALTER TABLE", "UPDATE ", "DELETE ", "DROP "):
        assert keyword not in index_section.upper(), keyword


@pytest.mark.skipif(
    os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
    reason="set RUN_POSTGRES_INTEGRATION=1 with local PostgreSQL env",
)
def test_group_indexes_exist_after_the_migration_on_postgresql():
    """Run the migration on a real server, twice, and read the indexes back from the catalog.

    The tables come from the ORM models. The second run must neither fail nor
    add a second index of the same name.
    """
    from sqlalchemy import create_engine, text

    from infrastructure.system_configuration.models import SystemConfiguration
    from management.db.identity import group as group_db
    from test.backend.database.postgres_scratch import scratch_database

    def index_definitions(engine):
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE schemaname = 'nexent' AND indexname LIKE 'idx_tenant_group_%' "
                    "ORDER BY indexname"
                )
            ).all()
        return dict(rows)

    with scratch_database("nexent_group_index") as settings:
        # psql runs each statement of the file on its own, outside a transaction.
        engine = create_engine(
            "postgresql+psycopg2://", connect_args=settings, isolation_level="AUTOCOMMIT"
        )
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE SCHEMA nexent")
            # The hierarchy migration also seeds the group member limit.
            SystemConfiguration.__table__.create(engine)
            group_db.TenantGroupInfo.__table__.create(engine)
            group_db.TenantGroupUser.__table__.create(engine)
            assert index_definitions(engine) == {}

            migration = _migration_sql(MIGRATION)
            # The runner hands the whole file to psql as one text.
            for _ in range(2):
                connection = engine.raw_connection()
                try:
                    connection.cursor().execute(migration)
                finally:
                    connection.close()

            definitions = index_definitions(engine)
            assert set(definitions) == set(EXPECTED_INDEXES)
            for name, (table, columns) in EXPECTED_INDEXES.items():
                assert definitions[name].startswith(f"CREATE INDEX {name} ON {table} USING btree ({columns})")
                # The catalog renders the predicate of the partial index in its own form.
                assert definitions[name].endswith("WHERE ((delete_flag)::text = 'N'::text)")
        finally:
            engine.dispose()
