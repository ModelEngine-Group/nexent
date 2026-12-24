# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

MIGRATIONS = Path(__file__).resolve().parents[3] / "deploy/sql/migrations"
BASE = MIGRATIONS / "v2.9.1_023_permission_evolution.sql"
INCREMENT = MIGRATIONS / "v2.9.2_007_resource_grant_migration.sql"
CORRECTION = MIGRATIONS / "v2.9.2_008_revoke_legacy_mcp_defaults.sql"


@pytest.fixture(scope="module")
def permission_sql():
    # Load the real renderer without opening the deployment database.
    result = subprocess.run(
        [shutil.which("bash") or "bash", "-c",
         'source common/run-sql-migrations.sh --off >/dev/null; split_migration_table; '
         'render_permission_migration "$1"', "bash", f"sql/migrations/{BASE.name}"],
        cwd=MIGRATIONS.parents[1],
        env={**os.environ, "NEXENT_SQL_MIGRATION_TABLE": "nexent.schema_migrations"},
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return result.stdout


@pytest.mark.case_id("SCHEMA-MIGRATION-D5-012")
@pytest.mark.stage("D5")
@pytest.mark.parametrize("rollout", ["develop", "initial", "backfilled", "cleaned", "combined", "fresh", "gap", "activated"])
def test_resource_grant_upgrade(rollout, permission_sql):
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"grant_upgrade_{uuid4().hex}"
    base = permission_sql.replace("nexent.", f"{schema}.").replace('"nexent".', f'"{schema}".')
    increment = "\n".join(path.read_text(encoding="utf-8") for path in (INCREMENT, CORRECTION))
    increment = increment.replace("nexent.", f"{schema}.")
    engine = create_engine(dsn, hide_parameters=True)
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
            connection.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
            _seed_legacy_resources(connection)
            if rollout == "gap":
                # The legacy importer combined groups and actions across all versions.
                connection.exec_driver_sql("""
                    INSERT INTO ag_tenant_agent_t VALUES
                        ('a', 21, 'agent-owner', 'EDIT', '1,2', 'N', 1),
                        ('a', 22, 'agent-owner', 'PRIVATE', '', 'N', 0),
                        ('a', 22, 'agent-owner', 'EDIT', '2', 'N', 1),
                        ('a', 23, 'agent-owner', 'EDIT', '2', 'N', 1);
                """)
            original = BASE.read_text(encoding="utf-8").replace("nexent.", f"{schema}.")
            connection.exec_driver_sql(base if rollout == "fresh" else original)
            if rollout == "fresh":
                assert not [row for row in _grant_rows(connection) if row[1] == "mcp"]
            _seed_rollout(connection, rollout)
            if rollout == "activated":
                connection.exec_driver_sql("""
                    INSERT INTO schema_migrations (migration_id, checksum, executed_at)
                    VALUES ('__once_tenant_resource_grants_v1', 'one-shot-v1', now() - interval '1 day');
                    INSERT INTO mcp_record_t VALUES ('a', 42, 'owner', 'owner', 'READ_ONLY', '', 'N');
                    INSERT INTO resource_grant_t
                        (tenant_id, resource_type, resource_id, scope, action, created_by, updated_by)
                    VALUES ('a', 'mcp', '42', 'all', 'edit', 'admin', 'admin');
                """)
                for _ in range(2):
                    connection.exec_driver_sql(increment)
                    assert [row[2] for row in _grant_rows(connection) if row[1] == "mcp"] == ["31", "32", "42"]
                return
            if rollout == "gap":
                _check_gap(connection, base, increment)
                return
            connection.exec_driver_sql(increment)

            expected = [
                ("a", "agent", "21", "groups", 1, "edit", "agent-owner"),
                ("a", "aidp_kb", "aidp", "groups", 1, "view", "aidp-owner"),
                ("a", "kb", "shared", "groups", 1, "edit", "kb-owner"),
                ("a", "mcp", "31", "all", None, "edit", "public-owner"),
                ("a", "mcp", "32", "groups", 2, "view", "mcp-owner"),
                ("a", "model", "51", "all", None, "use", ""),
                ("a", "model", "52", "groups", 2, "use", "owner"),
            ]
            if rollout in ("develop", "initial", "fresh"):
                expected.append(("a", "model", "53", "all", None, "use", "model-owner"))
            expected.extend([
                ("", "model", "56", "all", None, "use", ""),
                ("a", "skill", "41", "groups", 2, "edit", "skill-owner"),
            ])
            assert _grant_rows(connection) == expected
            refreshed = {("mcp", "31"), ("aidp_kb", "aidp")}
            if rollout not in ("cleaned", "combined"):
                refreshed.add(("model", "51"))
            for kind, key, creator, updater, updated_now, valid in connection.exec_driver_sql("""
                SELECT resource_type, resource_id, created_by, updated_by, update_time = CURRENT_TIMESTAMP,
                       delete_flag = 'N' AND create_time IS NOT NULL AND update_time IS NOT NULL
                FROM resource_grant_t WHERE delete_flag = 'N'
            """):
                assert valid
                if (kind, key) in refreshed or (rollout == "fresh" and kind != "model"):
                    assert updater == "migration:resource-grants" and updated_now
                else:
                    assert updater == creator
            if rollout != "fresh":
                assert connection.exec_driver_sql("""
                    SELECT count(*) FROM resource_grant_t WHERE resource_type = 'mcp'
                    AND resource_id IN ('37', '38', '39') AND delete_flag = 'Y'
                    AND updated_by = 'migration:resource-grants'
                """).scalar_one() == 3
            assert connection.exec_driver_sql(
                "SELECT count(*) FROM schema_migrations WHERE migration_id = '__once_tenant_resource_grants_v1'"
            ).scalar_one() == 1
            assert connection.exec_driver_sql(
                "SELECT count(*) FROM pg_indexes "
                "WHERE schemaname = current_schema() AND tablename = 'resource_grant_t' "
                "AND indexname IN ('idx_resource_grant_resource', 'idx_resource_grant_group')"
            ).scalar_one() == 2
            assert connection.exec_driver_sql(
                "SELECT group_ids, ingroup_permission FROM mcp_market_record_t"
            ).one() == ("1", "EDIT")
            assert connection.exec_driver_sql(
                "SELECT group_ids FROM knowledge_record_t WHERE index_name = 'shared'"
            ).scalar_one() == " 1,001,3,4,99,garbage"

            # A release bundle can replace every file entry. Only the logical marker survives.
            connection.exec_driver_sql("""
                DELETE FROM schema_migrations WHERE checksum <> 'one-shot-v1';
                INSERT INTO schema_migrations (migration_id, checksum) VALUES ('release-bundle', 'new-content');
            """)
            connection.exec_driver_sql(increment)
            assert _grant_rows(connection) == expected
            connection.exec_driver_sql(
                "DELETE FROM resource_grant_t WHERE resource_type = 'kb' "
                "OR (resource_type = 'model' AND resource_id IN ('51', '53'))"
            )
            # A cascade can regenerate empty-tenant defaults through the old migration.
            connection.exec_driver_sql(
                "INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, action) "
                "VALUES ('', 'model', '51', 'all', 'use'), ('', 'model', '53', 'all', 'use')"
            )
            connection.exec_driver_sql(increment)
            assert _grant_rows(connection) == [
                row for row in expected if row[1] != "kb" and row[2] not in ("51", "53")
            ]
            assert connection.exec_driver_sql("""
                SELECT count(*) FROM resource_grant_t WHERE resource_type = 'model'
                AND resource_id IN ('51', '53') AND tenant_id = '' AND delete_flag = 'Y'
                AND updated_by = 'migration:resource-grants'
            """).scalar_one() >= 2
            _check_mcp_replay(connection, base, increment)
    finally:
        engine.dispose()


def _check_gap(connection, base, increment):
    # Changes after the legacy migration was recorded, before explicit grants became authoritative.
    connection.exec_driver_sql("""
        INSERT INTO knowledge_record_t VALUES ('a', 'new', 'owner', 'READ_ONLY', '1,1,3,4', 'N');
        UPDATE knowledge_record_t SET ingroup_permission = 'PRIVATE' WHERE index_name = 'shared';
        UPDATE aidp_kb_permission_t SET group_ids = '[2]', ingroup_permission = 'EDIT' WHERE kb_id = 'aidp';
        UPDATE ag_tenant_agent_t SET ingroup_permission = 'READ_ONLY' WHERE agent_id = 21 AND version_no = 0;
        UPDATE ag_skill_info_t SET delete_flag = 'Y' WHERE skill_id = 41;
        UPDATE mcp_record_t SET group_ids = '', ingroup_permission = 'PRIVATE' WHERE mcp_id = 31;
        INSERT INTO mcp_record_t VALUES ('a', 40, 'owner', 'owner', 'READ_ONLY', NULL, 'N');
    """)
    connection.exec_driver_sql(increment)
    expected = [
        ("a", "agent", "21", "groups", 1, "view", "agent-owner"),
        ("a", "aidp_kb", "aidp", "groups", 2, "edit", "aidp-owner"),
        ("a", "kb", "new", "groups", 1, "view", "owner"),
        ("a", "mcp", "32", "groups", 2, "view", "mcp-owner"),
        ("a", "mcp", "40", "all", None, "edit", "owner"),
    ]
    assert [row for row in _grant_rows(connection) if row[1] != "model"] == expected
    assert connection.exec_driver_sql("""
        SELECT resource_id, group_id FROM resource_grant_t
        WHERE resource_type = 'agent' AND delete_flag = 'Y' AND updated_by = 'migration:resource-grants'
        ORDER BY resource_id, group_id
    """).all() == [("21", 1), ("21", 2), ("22", 2), ("23", 2)]
    connection.exec_driver_sql("""
        UPDATE resource_grant_t SET action = 'edit', updated_by = 'admin'
        WHERE resource_type = 'agent' AND resource_id = '21' AND delete_flag = 'N';
        UPDATE resource_grant_t SET delete_flag = 'Y', updated_by = 'admin'
        WHERE resource_type = 'kb' AND resource_id = 'new';
        UPDATE resource_grant_t SET action = 'view', updated_by = 'admin'
        WHERE resource_type = 'aidp_kb' AND delete_flag = 'N';
    """)
    current = _grant_rows(connection)
    for _ in range(2):
        connection.exec_driver_sql(base)
        connection.exec_driver_sql(increment)
        assert _grant_rows(connection) == current


def _check_mcp_replay(connection, base, increment):
    connection.exec_driver_sql("""
        UPDATE mcp_record_t SET group_ids = '', ingroup_permission = 'PRIVATE' WHERE mcp_id = 32;
        DELETE FROM resource_grant_t WHERE resource_type = 'mcp' AND resource_id = '32';
        INSERT INTO mcp_record_t VALUES
            ('a', 34, 'owner', 'owner', 'READ_ONLY', NULL, 'N'),
            ('a', 35, 'owner', 'owner', 'READ_ONLY', '', 'N'),
            ('a', 36, 'owner', 'owner', 'READ_ONLY', '2', 'N');
        INSERT INTO resource_grant_t
            (tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by)
        VALUES ('a', 'mcp', '35', 'all', NULL, 'view', 'owner', 'owner'),
               ('a', 'mcp', '36', 'groups', 2, 'view', 'owner', 'owner');
    """)
    # 32 was made private, 34 was created without grants. Neither should be shared.
    for _ in range(2):
        connection.exec_driver_sql(base)
        connection.exec_driver_sql(increment)
        assert [row for row in _grant_rows(connection) if row[1] == "mcp"] == [
            ("a", "mcp", "31", "all", None, "edit", "public-owner"),
            ("a", "mcp", "35", "all", None, "view", "owner"),
            ("a", "mcp", "36", "groups", 2, "view", "owner"),
        ]


def _seed_rollout(connection, rollout):
    connection.exec_driver_sql(
        "INSERT INTO schema_migrations (migration_id, checksum, executed_at) "
        "VALUES ('renamed-base', %s, now() - interval '1 day')",
        (hashlib.sha256(BASE.read_bytes()).hexdigest(),),
    )
    connection.exec_driver_sql("""
        UPDATE resource_grant_t SET update_time = now() - interval '1 day'
            WHERE resource_id IN ('51', '31', 'aidp');
        UPDATE resource_grant_t SET create_time = now() - interval '2 days'
            WHERE resource_id = '51' OR resource_type = 'mcp';
        INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by)
            VALUES ('a', 'model', '52', 'groups', 2, 'use', 'owner', 'owner');
        INSERT INTO model_record_t VALUES
            ('a', 53, 'N', 'model-owner', 'model-owner'), ('a', 54, 'Y', 'deleted-owner', 'deleted-owner');
        DELETE FROM resource_grant_t WHERE resource_type = 'model' AND resource_id = '55';
    """)
    if rollout in ("develop", "gap", "fresh", "activated"):
        return
    if rollout == "combined":
        # A deployment of the original increment has no logical marker yet.
        connection.exec_driver_sql("""
            INSERT INTO schema_migrations (migration_id, checksum)
                VALUES ('renamed-combined', '3f8af3a434f40d49213d2fbbcea40a425fd5870e073be29516805cdc282efbf0');
            UPDATE resource_grant_t SET tenant_id = 'a' WHERE resource_id = '51';
            INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, action)
                VALUES ('', 'model', '55', 'all', 'use');
        """)
        return
    connection.exec_driver_sql("""
        INSERT INTO schema_migrations (migration_id, checksum, executed_at)
            VALUES ('renamed-initial', 'aee7b90121fbe4d373690498c9158b4adf674283edf2e37e59fc7ca55b7687f8',
                    now() - interval '1 day');
        INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, action)
            VALUES ('', 'model', '55', 'all', 'use');
    """)
    if rollout in ("backfilled", "cleaned"):
        # Model 53 was backfilled and then explicitly revoked.
        connection.exec_driver_sql("""
            INSERT INTO schema_migrations (migration_id, checksum)
                VALUES ('renamed-backfill', 'e5bd69f2c26ff942b326a439cbf03f8f9a2466af049954dc7b995a14f1a64679');
            INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, action)
                VALUES ('', 'model', '53', 'all', 'use');
        """)
    if rollout == "cleaned":
        connection.exec_driver_sql("""
            INSERT INTO schema_migrations (migration_id, checksum)
                VALUES ('renamed-cleanup', '7d81edb6c1b39733b6d19a80fc57167d83272a01c37fbab764e0890b1d1890db');
            UPDATE resource_grant_t SET tenant_id = 'a' WHERE resource_id = '51';
        """)


def _grant_rows(connection):
    return connection.exec_driver_sql(
        "SELECT tenant_id, resource_type, resource_id, scope, group_id, action, created_by "
        "FROM resource_grant_t WHERE delete_flag = 'N' ORDER BY resource_type, resource_id, group_id"
    ).all()


def _seed_legacy_resources(connection):
    connection.exec_driver_sql("""
        CREATE TABLE role_permission_t (role_id integer);
        CREATE TABLE user_account_t (user_id text);
        CREATE TABLE tenant_group_info_t (group_id integer, tenant_id text, delete_flag text);
        INSERT INTO tenant_group_info_t VALUES (1, 'a', 'N'), (2, 'a', 'N'), (3, 'b', 'N'), (4, 'a', 'Y');

        CREATE TABLE knowledge_record_t (
            tenant_id text, index_name text, created_by text, ingroup_permission text, group_ids text, delete_flag text
        );
        INSERT INTO knowledge_record_t VALUES
            ('a', 'shared', 'kb-owner', 'EDIT', ' 1,001,3,4,99,garbage', 'N'),
            ('a', 'private', 'kb-owner', 'PRIVATE', '1', 'N'),
            ('a', 'deleted', 'kb-owner', 'EDIT', '1', 'Y'),
            ('a', 'personal', 'kb-owner', 'READ_ONLY', '', 'N');

        CREATE TABLE aidp_kb_permission_t (
            tenant_id text, kb_id text, created_by text, owner_user_id text,
            ingroup_permission text, group_ids jsonb, delete_flag text
        );
        INSERT INTO aidp_kb_permission_t VALUES
            ('a', 'aidp', '', 'aidp-owner', 'READ_ONLY', '[1, "1", 3, 4]', 'N'),
            ('a', 'malformed', 'aidp-owner', 'aidp-owner', 'EDIT', '{"group": 1}', 'N');

        CREATE TABLE ag_tenant_agent_t (
            tenant_id text, agent_id integer, created_by text, ingroup_permission text, group_ids text, delete_flag text,
            version_no integer NOT NULL DEFAULT 0, PRIMARY KEY (agent_id, version_no)
        );
        INSERT INTO ag_tenant_agent_t VALUES ('a', 21, 'agent-owner', 'EDIT', '1', 'N', 0);
        CREATE TABLE ag_skill_info_t (
            tenant_id text, skill_id integer, created_by text, ingroup_permission text, group_ids text, delete_flag text
        );
        INSERT INTO ag_skill_info_t VALUES ('a', 41, 'skill-owner', 'EDIT', '2', 'N');

        CREATE TABLE mcp_record_t (
            tenant_id text, mcp_id integer, created_by text, user_id text,
            ingroup_permission text, group_ids text, delete_flag text
        );
        INSERT INTO mcp_record_t VALUES
            ('a', 31, NULL, 'public-owner', 'READ_ONLY', NULL, 'N'),
            ('a', 37, 'owner', 'owner', 'PRIVATE', '', 'N'),
            ('a', 38, 'owner', 'owner', 'READ_ONLY', '', 'N'),
            ('a', 39, 'owner', 'owner', 'PRIVATE', NULL, 'N'),
            ('a', 32, 'mcp-owner', NULL, 'READ_ONLY', '2', 'N'),
            ('a', 33, 'mcp-owner', NULL, 'EDIT', '3', 'N');
        CREATE TABLE mcp_market_record_t (group_ids text, ingroup_permission text);
        INSERT INTO mcp_market_record_t VALUES ('1', 'EDIT');

        CREATE TABLE schema_migrations (
            migration_id text PRIMARY KEY, checksum text NOT NULL, executed_at timestamptz DEFAULT now()
        );
        CREATE TABLE model_record_t (
            tenant_id text, model_id integer, delete_flag text, created_by text, updated_by text,
            create_time timestamp DEFAULT now()
        );
        INSERT INTO model_record_t VALUES
            ('a', 51, 'N', 'existing-owner', 'existing-owner', now() - interval '3 days'),
            ('a', 52, 'N', 'owner', 'owner', now() - interval '3 days'),
            ('a', 55, 'N', 'owner', 'owner', now() - interval '3 days'), ('', 56, 'N', '', '', DEFAULT);
    """)
