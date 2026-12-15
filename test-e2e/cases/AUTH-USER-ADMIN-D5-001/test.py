# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D5: permission schema replay on a disposable prior-version database."""

from pathlib import Path

import psycopg2
import pytest
from psycopg2 import sql

from local_auth import disposable_database

pytestmark = [pytest.mark.case_id("AUTH-USER-ADMIN-D5-001"), pytest.mark.stage("D5")]
MIGRATION = Path(__file__).resolve().parents[3] / "deploy/sql/migrations/v2.9.1_023_permission_evolution.sql"


def test_permission_schema_backfills_legacy_access_and_replays_safely():
    with disposable_database() as dsn, psycopg2.connect(dsn) as conn, conn.cursor() as cursor:
        cursor.execute("""
            CREATE SCHEMA nexent;
            CREATE TABLE nexent.user_account_t (user_id text, user_roles varchar(30)[]);
            INSERT INTO nexent.user_account_t VALUES ('operator', ARRAY['ADMIN','DEV']);
            CREATE TABLE nexent.role_permission_t (id int, permission_type text, permission_subtype text);
            INSERT INTO nexent.role_permission_t VALUES (1, 'KB', 'READ');
            CREATE TABLE nexent.tenant_group_info_t (
                group_id integer PRIMARY KEY, tenant_id text, delete_flag char(1), parent_group_id integer
            );
            INSERT INTO nexent.tenant_group_info_t VALUES
                (1, 'tenant', 'N', NULL), (2, 'tenant', 'N', 1),
                (3, 'other', 'N', NULL), (4, 'tenant', 'Y', NULL);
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
        migration = MIGRATION.read_text(encoding="utf-8")
        cursor.execute(migration)

        cursor.execute("SELECT user_roles, must_change_password FROM nexent.user_account_t")
        assert cursor.fetchall() == [(["ADMIN", "DEV"], False)]
        cursor.execute("SELECT permission_type, permission_subtype, tenant_id FROM nexent.role_permission_t")
        assert cursor.fetchall() == [("KB", "READ", "")]
        cursor.execute("SELECT role_id FROM nexent.role_t WHERE is_builtin")
        assert {row[0] for row in cursor.fetchall()} == {"SU", "ADMIN", "DEV", "USER", "OPS", "ASSET_OWNER"}
        cursor.execute("SELECT nextval('nexent.role_t_custom_role_id_seq')")
        assert cursor.fetchone() == (10001,)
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
        cursor.execute("SELECT nextval('nexent.role_t_custom_role_id_seq')")
        assert cursor.fetchone() == (10002,)
