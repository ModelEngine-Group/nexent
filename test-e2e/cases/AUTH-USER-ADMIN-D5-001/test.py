# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D5: permission schema replay on a disposable prior-version database."""

from pathlib import Path

import psycopg2
import pytest
from psycopg2 import sql

from local_auth import disposable_database

from shared.merged_migrations import merged_migration_sql

pytestmark = [pytest.mark.case_id("AUTH-USER-ADMIN-D5-001"), pytest.mark.stage("D5")]
MIGRATIONS = Path(__file__).resolve().parents[3] / "deploy/sql/migrations"
PERMISSIONS = MIGRATIONS / "v2.9.1_023_permission_evolution.sql"
USERNAMES = MIGRATIONS / "v2.9.1_024_account_usernames.sql"


def test_permission_schema_backfills_legacy_access_and_replays_safely():
    with disposable_database() as dsn, psycopg2.connect(dsn) as conn, conn.cursor() as cursor:
        cursor.execute("""
            CREATE SCHEMA nexent;
            CREATE TABLE nexent.user_account_t (user_id text, user_roles varchar(30)[]);
            INSERT INTO nexent.user_account_t VALUES ('operator', ARRAY['ADMIN','DEV']);
            CREATE TABLE nexent.role_permission_t (id int, permission_type text, permission_subtype text);
            INSERT INTO nexent.role_permission_t VALUES (1, 'KB', 'READ');
            CREATE TABLE nexent.tenant_group_info_t (
                group_id integer PRIMARY KEY, tenant_id text, delete_flag char(1),
                parent_group_id integer, group_path varchar(128)
            );
            INSERT INTO nexent.tenant_group_info_t VALUES
                (1, 'tenant', 'N', NULL, '/1/'), (2, 'tenant', 'N', 1, '/1/2/'),
                (3, 'other', 'N', NULL, '/3/'), (4, 'tenant', 'Y', NULL, '/4/');
            CREATE TABLE nexent.aidp_kb_permission_t (
                kb_id text, tenant_id text, created_by text, owner_user_id text,
                group_ids jsonb, ingroup_permission text, delete_flag char(1)
            );
            INSERT INTO nexent.aidp_kb_permission_t VALUES
                ('aidp-shared', 'tenant', NULL, 'operator', '[2, 3, 4]', 'EDIT', 'N');
            CREATE TABLE nexent.model_record_t (model_id integer, delete_flag char(1));
            INSERT INTO nexent.model_record_t VALUES (7, 'N'), (8, 'Y');
        """)
        for table, key, data_type in (
            ("knowledge_record_t", "index_name", "text"),
            ("ag_tenant_agent_t", "agent_id", "integer"),
            ("mcp_record_t", "mcp_id", "integer"),
            ("ag_skill_info_t", "skill_id", "integer"),
        ):
            cursor.execute(sql.SQL("""
                CREATE TABLE nexent.{} (
                    {} {}, tenant_id text, created_by text,
                    group_ids text, ingroup_permission text, delete_flag char(1)
                )
            """).format(sql.Identifier(table), sql.Identifier(key), sql.SQL(data_type)))

        cursor.execute("""
            INSERT INTO nexent.knowledge_record_t VALUES
                ('shared', 'tenant', 'operator', '1,1,2,3,4,9999999999', 'READ_ONLY', 'N'),
                ('private', 'tenant', 'operator', '1', 'PRIVATE', 'N'),
                ('empty', 'tenant', 'operator', '', 'EDIT', 'N');
            INSERT INTO nexent.ag_tenant_agent_t VALUES (31, 'tenant', 'operator', '1', 'EDIT', 'N');
            INSERT INTO nexent.mcp_record_t VALUES
                (41, 'tenant', 'operator', NULL, 'PRIVATE', 'N'),
                (42, 'tenant', 'operator', '2', 'READ_ONLY', 'N');
            INSERT INTO nexent.ag_skill_info_t VALUES (51, 'tenant', 'operator', '1', 'READ_ONLY', 'N');
        """)
        migration = merged_migration_sql(PERMISSIONS.name)
        cursor.execute(migration)

        cursor.execute("SELECT user_roles, must_change_password FROM nexent.user_account_t")
        assert cursor.fetchall() == [(["ADMIN", "DEV"], False)]
        cursor.execute("SELECT permission_type, permission_subtype, tenant_id FROM nexent.role_permission_t")
        assert cursor.fetchall() == [("KB", "READ", "")]
        cursor.execute("SELECT to_regclass('nexent.role_tenant_t')")
        assert cursor.fetchone() == (None,)
        cursor.execute("""
            SELECT is_identity, data_type, column_default
            FROM information_schema.columns
            WHERE table_schema = 'nexent' AND table_name = 'resource_grant_t' AND column_name = 'grant_id'
        """)
        is_identity, data_type, default = cursor.fetchone()
        assert (is_identity, data_type) == ("NO", "integer")
        assert default.startswith("nextval(")
        cursor.execute("SELECT group_path FROM nexent.tenant_group_info_t WHERE group_id IN (1, 2) ORDER BY group_id")
        assert cursor.fetchall() == [("/1/",), ("/1/2/",)]

        grants = """
            SELECT resource_type, resource_id, group_id, scope, action
            FROM nexent.resource_grant_t
            ORDER BY resource_type, resource_id, group_id
        """
        cursor.execute(grants)
        first = cursor.fetchall()
        assert first == [
            ("agent", "31", 1, "groups", "edit"),
            ("aidp_kb", "aidp-shared", 2, "groups", "edit"),
            ("kb", "shared", 1, "groups", "view"),
            ("kb", "shared", 2, "groups", "view"),
            ("mcp", "41", None, "all", "edit"),
            ("mcp", "42", 2, "groups", "view"),
            ("model", "7", None, "all", "use"),
            ("skill", "51", 1, "groups", "view"),
        ]
        cursor.execute("UPDATE nexent.user_account_t SET must_change_password = TRUE")
        cursor.execute(migration)
        cursor.execute(grants)
        assert cursor.fetchall() == first
        cursor.execute("SELECT must_change_password FROM nexent.user_account_t")
        assert cursor.fetchall() == [(True,)]

def test_username_backfill_audits_only_accounts_updated_and_preserves_replay_state():
    with disposable_database() as dsn, psycopg2.connect(dsn) as conn, conn.cursor() as cursor:
        cursor.execute("""
            CREATE SCHEMA nexent;
            CREATE TABLE nexent.user_account_t (
                account_id int PRIMARY KEY, username varchar(100), source_metadata jsonb,
                delete_flag char(1), updated_by varchar(100), update_time timestamp
            );
            INSERT INTO nexent.user_account_t VALUES
                (1, NULL, '{"display_name": " Migrated User "}', 'N', 'old', '2020-01-01'),
                (2, 'Chosen name', '{"display_name": "Old Name"}', 'N', 'owner', '2020-01-01'),
                (3, NULL, '{"display_name": "legacy@example.com"}', 'N', 'old', '2020-01-01'),
                (4, NULL, '{"display_name": "Duplicate"}', 'N', 'old', '2020-01-01'),
                (5, NULL, '{"display_name": "duplicate"}', 'N', 'old', '2020-01-01'),
                (6, NULL, '{"display_name": "Deleted User"}', 'Y', 'old', '2020-01-01');
        """)
        migration = merged_migration_sql(USERNAMES.name)
        cursor.execute(migration)
        cursor.execute("""
            SELECT username, updated_by, update_time > timestamp '2020-01-01'
            FROM nexent.user_account_t ORDER BY account_id
        """)
        assert cursor.fetchall() == [
            ("Migrated User", "system", True),
            ("Chosen name", "owner", False),
            (None, "old", False), (None, "old", False), (None, "old", False), (None, "old", False),
        ]
        state = "SELECT username, updated_by, update_time FROM nexent.user_account_t ORDER BY account_id"
        cursor.execute(state)
        first = cursor.fetchall()
        conn.commit()

        cursor.execute(migration)
        cursor.execute(state)
        assert cursor.fetchall() == first


def test_email_username_backfill_skips_conflicts_and_preserves_login_and_replay():
    with disposable_database() as dsn, psycopg2.connect(dsn) as conn, conn.cursor() as cursor:
        cursor.execute("""
            CREATE SCHEMA nexent;
            CREATE TABLE nexent.user_account_t (
                account_id int PRIMARY KEY, user_email varchar(255), username varchar(100),
                source_metadata jsonb, delete_flag char(1) DEFAULT 'N',
                updated_by text DEFAULT 'owner', update_time timestamp DEFAULT '2020-01-01',
                password_hash text DEFAULT 'existing', password_login_enabled boolean DEFAULT true
            );
            INSERT INTO nexent.user_account_t (account_id, user_email, username) VALUES
                (1, 'a@a.a', NULL), (2, 'First.Last+tag@example.org', ''),
                (3, 'space@example.org', '   '), (4, 'owner@example.org', 'Chosen'),
                (5, 'chosen@example.org', NULL), (6, 'Twin@one.org', NULL),
                (7, 'twin@two.org', NULL), (8, NULL, NULL), (9, 'no-domain', NULL),
                (10, 'a@b@c', NULL), (11, '@example.org', NULL), (12, 'missing@', NULL),
                (13, 'bad name@example.org', NULL), (14, repeat('x', 101) || '@org', NULL),
                (15, repeat('y', 100) || '@org', NULL), (16, 'gone@org', NULL),
                (17, 'former@org', 'Available'), (18, 'available@org', NULL);
            UPDATE nexent.user_account_t SET delete_flag = 'Y' WHERE account_id IN (16, 17);
            INSERT INTO nexent.user_account_t (account_id, user_email, source_metadata) VALUES
                (19, 'mail@org', '{"display_name": "Imported"}'),
                (20, 'imported@org', NULL), (21, 'fallback@org', '{"display_name": "fallback@org"}');
        """)
        login = "SELECT account_id, user_email, password_hash, password_login_enabled FROM nexent.user_account_t ORDER BY 1"
        cursor.execute(login)
        credentials = cursor.fetchall()
        cursor.execute(merged_migration_sql(USERNAMES.name))
        migration = merged_migration_sql((MIGRATIONS / "v2.9.2_003_email_usernames.sql").name)
        cursor.execute(migration)
        cursor.execute("""
            SELECT account_id, username, updated_by, update_time > timestamp '2020-01-01'
            FROM nexent.user_account_t ORDER BY account_id
        """)
        changed = {1: "a", 2: "First.Last+tag", 3: "space", 15: "y" * 100,
                   18: "available", 19: "Imported", 21: "fallback"}
        original = {4: "Chosen", 17: "Available"}
        assert cursor.fetchall() == [
            (key, changed[key], "system", True) if key in changed else (key, original.get(key), "owner", False)
            for key in range(1, 22)
        ]
        cursor.execute(login)
        assert cursor.fetchall() == credentials
        cursor.execute("UPDATE nexent.user_account_t SET username = 'Personal', updated_by = 'user' WHERE account_id = 1")
        state = "SELECT * FROM nexent.user_account_t ORDER BY account_id"
        cursor.execute(state)
        before = cursor.fetchall()
        conn.commit()
        cursor.execute(migration)
        cursor.execute(state)
        assert cursor.fetchall() == before
