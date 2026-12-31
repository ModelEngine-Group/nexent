# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The group path repair migration rebuilds group_path from parent_group_id and is repeatable."""

import os
import sqlite3
import uuid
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
TABLE = "nexent.tenant_group_info_t"

# The columns the migration reads and writes, with the types of the real table.
CREATE_TABLE = """
    CREATE TABLE nexent.tenant_group_info_t (
        group_id SERIAL PRIMARY KEY,
        tenant_id VARCHAR(100) NOT NULL,
        group_name VARCHAR(100) NOT NULL,
        parent_group_id INTEGER,
        group_path VARCHAR(128),
        delete_flag VARCHAR(1) DEFAULT 'N'
    )
"""
# SQLite has no SERIAL and no column lengths.
CREATE_TABLE_SQLITE = """
    CREATE TABLE nexent.tenant_group_info_t (
        group_id INTEGER PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        group_name TEXT NOT NULL,
        parent_group_id INTEGER,
        group_path TEXT,
        delete_flag TEXT DEFAULT 'N'
    )
"""

TENANT_CREATED_AFTER_UPGRADE = "tenant-created-after-upgrade"
TENANT_UPGRADED_WITH_GROUPS = "tenant-upgraded-with-groups"
TENANT_DELETED = "tenant-deleted"

# A default group that never received a path, and what the application wrote
# below it while that path was missing. parent_group_id is correct in every row.
# (group_id, parent_group_id, group_path)
DEFAULT_GROUP_WITHOUT_PATH = (7, None, None)
CHILD_SKIPPING_THE_DEFAULT_GROUP = (12, 7, "/12/")
GRANDCHILD_BUILT_ON_THE_WRONG_CHILD_PATH = (20, 12, "/12/20/")
GROUP_MOVED_UNDER_THE_DEFAULT_GROUP = (30, 7, "/30/")

# Groups of a tenant that existed before the hierarchy, with the paths the
# hierarchy migration and the application wrote for them.
UPGRADED_ROOT = (3, None, "/3/")
UPGRADED_CHILD = (5, 3, "/3/5/")
UPGRADED_DELETED_CHILD = (50, 3, "/3/50/")

# The default group of a deleted tenant, and a group that stayed below it when
# a batch delete found none of the children by the default group's path.
DELETED_DEFAULT_GROUP = (40, None, None)
GROUP_LEFT_BELOW_THE_DELETED_DEFAULT_GROUP = (41, 40, "/41/")

# A group whose parent row is gone. No walk from the top level can reach it.
GROUP_WITHOUT_A_PARENT_ROW = (60, 999, "/60/")


def _statements(sql):
    """Split a migration into its statements without the comments between them."""
    without_comments = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    return [part.strip() for part in without_comments.split(";") if part.strip()]


class _Database:
    """Group table on a database engine, seeded and read back by group ID."""

    placeholder = "?"

    def __init__(self, connection):
        self.connection = connection

    def paths(self):
        cursor = self.connection.cursor()
        cursor.execute(f"SELECT group_id, group_path FROM {TABLE}")
        return dict(cursor.fetchall())

    def seed(self, rows, tenant=TENANT_CREATED_AFTER_UPGRADE, delete_flag="N"):
        """Insert (group_id, parent_group_id, group_path) rows of one tenant."""
        # executemany fills one row of placeholders per call.
        values = "(" + ", ".join([self.placeholder] * 6) + ")"
        parameters = [
            (group_id, tenant, f"Group {group_id}", parent_group_id, group_path, delete_flag)
            for group_id, parent_group_id, group_path in rows
        ]
        self.connection.cursor().executemany(
            f"INSERT INTO {TABLE} (group_id, tenant_id, group_name, parent_group_id, group_path,"
            f" delete_flag) VALUES {values}",
            parameters,
        )


class _SqliteStandIn(_Database):
    """In-memory SQLite database standing in for PostgreSQL.

    SQLite runs the same recursive query and the same UPDATE ... FROM as
    PostgreSQL. The one difference is the "::text" cast, which SQLite does not
    parse: it is removed here because "||" already turns an integer into text.
    """

    def __init__(self):
        super().__init__(sqlite3.connect(":memory:", isolation_level=None))
        self.connection.execute("ATTACH DATABASE ':memory:' AS nexent")
        self.connection.execute(CREATE_TABLE_SQLITE)

    def apply(self, sql):
        # Only the path repair statements (sections 3-4) are run: the merged
        # file also declares columns and comments SQLite cannot parse, and
        # seeds a configuration table this stand-in does not hold.
        repair = "-- 3." + sql.split("-- 3.")[1].split("-- 5.")[0]
        for statement in _statements(repair):
            self.connection.execute(statement.replace("::text", ""))

    def close(self):
        self.connection.close()


class _PostgresDatabase(_Database):
    """Database on a real PostgreSQL server that runs the file exactly as it is."""

    placeholder = "%s"

    def apply(self, sql):
        # The runner hands the whole file to psql as one text. The merged file
        # also creates indexes and seeds the configuration table, which need
        # the full schema; only the path repair statements are run here.
        repair = "-- 3." + sql.split("-- 3.")[1].split("-- 5.")[0]
        self.connection.cursor().execute(repair)

    def close(self):
        self.connection.close()


def _postgres_connection(dbname):
    return {
        "host": os.environ["POSTGRES_HOST"],
        "port": os.environ["POSTGRES_PORT"],
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ.get("NEXENT_POSTGRES_PASSWORD"),
        "dbname": dbname,
    }


@pytest.fixture(params=[
    "sqlite",
    pytest.param(
        "postgresql",
        marks=pytest.mark.skipif(
            os.getenv("RUN_POSTGRES_INTEGRATION") != "1",
            reason="set RUN_POSTGRES_INTEGRATION=1 with local PostgreSQL env",
        ),
    ),
])
def database(request):
    """A database holding the group table: on SQLite always, on PostgreSQL when asked for.

    The PostgreSQL case creates a database of its own on the server named by
    the POSTGRES_* variables, runs the migration there and drops the database
    again, so nothing in an existing database is read or changed.
    """
    if request.param == "sqlite":
        stand_in = _SqliteStandIn()
        try:
            yield stand_in
        finally:
            stand_in.close()
        return

    import psycopg2  # Only the PostgreSQL case needs the driver

    scratch_name = f"nexent_group_path_ut_{uuid.uuid4().hex[:12]}"
    admin = psycopg2.connect(**_postgres_connection(os.environ["POSTGRES_DB"]))
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(f'CREATE DATABASE "{scratch_name}"')
        connection = psycopg2.connect(**_postgres_connection(scratch_name))
        connection.autocommit = True
        try:
            with connection.cursor() as cursor:
                cursor.execute("CREATE SCHEMA nexent")
                cursor.execute(CREATE_TABLE)
            yield _PostgresDatabase(connection)
        finally:
            connection.close()
    finally:
        with admin.cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{scratch_name}"')
        admin.close()


def _apply_migration(database):
    database.apply(_migration_sql(MIGRATION))


def test_default_group_without_a_path_gets_the_path_of_a_top_level_group(database):
    """A default group created after the hierarchy migration is stored without a path."""
    database.seed([DEFAULT_GROUP_WITHOUT_PATH])

    _apply_migration(database)

    assert database.paths() == {7: "/7/"}


def test_child_of_a_path_less_default_group_is_rebuilt_from_the_parent(database):
    """The child skipped the default group's ID because the application used "/" for the missing path."""
    database.seed([DEFAULT_GROUP_WITHOUT_PATH, CHILD_SKIPPING_THE_DEFAULT_GROUP])

    _apply_migration(database)

    assert database.paths() == {7: "/7/", 12: "/7/12/"}


def test_grandchildren_follow_the_rebuilt_path_of_their_parent(database):
    """A grandchild is derived from the rebuilt path of its parent, not from the stored one.

    The child's path lacks the default group, and the grandchild's was built on
    top of that wrong path. Deriving the grandchild from the path still stored
    for its parent would leave the default group missing from it.
    """
    database.seed([
        DEFAULT_GROUP_WITHOUT_PATH,
        CHILD_SKIPPING_THE_DEFAULT_GROUP,
        GRANDCHILD_BUILT_ON_THE_WRONG_CHILD_PATH,
    ])

    _apply_migration(database)

    assert database.paths() == {7: "/7/", 12: "/7/12/", 20: "/7/12/20/"}


def test_group_moved_under_a_path_less_default_group_is_rebuilt(database):
    """A top-level group moved under the default group kept its top-level path."""
    database.seed([DEFAULT_GROUP_WITHOUT_PATH, GROUP_MOVED_UNDER_THE_DEFAULT_GROUP])

    _apply_migration(database)

    assert database.paths() == {7: "/7/", 30: "/7/30/"}


def test_group_below_a_deleted_default_group_follows_its_parent(database):
    """An active group below a deleted default group is reached through the deleted row.

    The deleted default group has no path of its own to offer, so the path of
    the group below it is rebuilt from both IDs.
    """
    database.seed([DELETED_DEFAULT_GROUP], tenant=TENANT_DELETED, delete_flag="Y")
    database.seed([GROUP_LEFT_BELOW_THE_DELETED_DEFAULT_GROUP], tenant=TENANT_DELETED)

    _apply_migration(database)

    assert database.paths() == {40: "/40/", 41: "/40/41/"}


def test_groups_with_a_correct_path_are_left_alone(database):
    """Nothing changes for groups whose path already describes their parent chain.

    A soft-deleted child is not rewritten, and a group whose parent row is
    missing cannot be reached from the top level, so it keeps its path too.
    """
    database.seed([UPGRADED_ROOT, UPGRADED_CHILD], tenant=TENANT_UPGRADED_WITH_GROUPS)
    database.seed(
        [UPGRADED_DELETED_CHILD], tenant=TENANT_UPGRADED_WITH_GROUPS, delete_flag="Y"
    )
    database.seed([GROUP_WITHOUT_A_PARENT_ROW])
    before = database.paths()
    assert before == {3: "/3/", 5: "/3/5/", 50: "/3/50/", 60: "/60/"}

    _apply_migration(database)

    assert database.paths() == before


def test_second_run_changes_nothing(database):
    """Every kind of row at once: one run repairs them and the next finds nothing to do."""
    database.seed([
        DEFAULT_GROUP_WITHOUT_PATH,
        CHILD_SKIPPING_THE_DEFAULT_GROUP,
        GRANDCHILD_BUILT_ON_THE_WRONG_CHILD_PATH,
        GROUP_MOVED_UNDER_THE_DEFAULT_GROUP,
        GROUP_WITHOUT_A_PARENT_ROW,
    ])
    database.seed([UPGRADED_ROOT, UPGRADED_CHILD], tenant=TENANT_UPGRADED_WITH_GROUPS)
    database.seed(
        [UPGRADED_DELETED_CHILD], tenant=TENANT_UPGRADED_WITH_GROUPS, delete_flag="Y"
    )
    database.seed([DELETED_DEFAULT_GROUP], tenant=TENANT_DELETED, delete_flag="Y")
    database.seed([GROUP_LEFT_BELOW_THE_DELETED_DEFAULT_GROUP], tenant=TENANT_DELETED)

    _apply_migration(database)
    repaired = database.paths()
    assert repaired == {
        3: "/3/", 5: "/3/5/", 50: "/3/50/",
        7: "/7/", 12: "/7/12/", 20: "/7/12/20/", 30: "/7/30/", 60: "/60/",
        40: "/40/", 41: "/40/41/",
    }

    _apply_migration(database)

    assert database.paths() == repaired
