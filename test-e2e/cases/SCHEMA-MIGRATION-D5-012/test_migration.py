# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "deploy/sql/migrations/v2.9.0_021_permission_evolution.sql"
)
MODEL_BACKFILL = MIGRATION.with_name("v2.9.1_023_model_grant_backfill.sql")
MODEL_CLEANUP = MIGRATION.with_name("v2.9.2_003_model_grant_tenant_cleanup.sql")


@pytest.mark.case_id("SCHEMA-MIGRATION-D5-012")
@pytest.mark.stage("D5")
def test_resource_grant_upgrade():
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"grant_upgrade_{uuid4().hex}"
    source = MIGRATION.read_text(encoding="utf-8").replace("nexent.", f"{schema}.")
    engine = create_engine(dsn, hide_parameters=True)
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
            connection.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
            _seed_legacy_resources(connection)
            connection.exec_driver_sql(source)

            assert _grant_rows(connection) == [
                ("a", "agent", "21", "groups", 1, "edit", "agent-owner"),
                ("a", "aidp_kb", "aidp", "groups", 1, "view", "aidp-owner"),
                ("a", "kb", "shared", "groups", 1, "edit", "kb-owner"),
                ("a", "mcp", "31", "all", None, "edit", "public-owner"),
                ("a", "mcp", "32", "groups", 2, "view", "mcp-owner"),
                ("a", "model", "51", "all", None, "use", ""),
                ("a", "skill", "41", "groups", 2, "edit", "skill-owner"),
            ]
            audit = connection.exec_driver_sql(
                "SELECT bool_and(created_by = updated_by AND delete_flag = 'N' "
                "AND create_time IS NOT NULL AND update_time IS NOT NULL) FROM resource_grant_t"
            ).scalar_one()
            assert audit is True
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

            initial = _grant_rows(connection)
            connection.exec_driver_sql(source)
            assert _grant_rows(connection) == initial
            connection.exec_driver_sql("DELETE FROM resource_grant_t WHERE resource_type = 'kb'")
            connection.exec_driver_sql(source)
            assert _grant_rows(connection) == [row for row in initial if row[1] != "kb"]

            # Model creation between the grant-table upgrade and model-grant rollout
            # did not create grant rows. A later deployment must fill just that gap.
            model_backfill = MODEL_BACKFILL.read_text(encoding="utf-8").replace("nexent.", f"{schema}.")
            connection.exec_driver_sql(
                "INSERT INTO schema_migrations (migration_id, executed_at) VALUES (%s, now() - interval '1 day')",
                (MIGRATION.name,),
            )
            connection.exec_driver_sql(
                "INSERT INTO model_record_t VALUES ('a', 55, 'N', 'owner', 'owner', now() - interval '2 days')"
            )
            connection.exec_driver_sql(
                "INSERT INTO model_record_t VALUES ('a', 53, 'N', 'model-owner', 'model-owner'), "
                "('a', 54, 'Y', 'deleted-owner', 'deleted-owner')"
            )
            connection.exec_driver_sql(
                "UPDATE resource_grant_t SET scope = 'groups', group_id = 2 WHERE resource_type = 'model'"
            )
            connection.exec_driver_sql(model_backfill)
            assert [row for row in _grant_rows(connection) if row[1] == "model"] == [
                ("a", "model", "51", "groups", 2, "use", ""),
                ("a", "model", "53", "all", None, "use", "model-owner"),
            ]
            connection.exec_driver_sql(
                "INSERT INTO schema_migrations (migration_id) VALUES (%s)", (MODEL_BACKFILL.name,)
            )
            connection.exec_driver_sql("DELETE FROM resource_grant_t WHERE resource_type = 'model' AND resource_id = '53'")
            connection.exec_driver_sql(model_backfill)
            assert [row for row in _grant_rows(connection) if row[1] == "model"] == [
                ("a", "model", "51", "groups", 2, "use", ""),
            ]

            # Simulate a second migration that uses an empty tenant for every model.
            connection.exec_driver_sql("INSERT INTO model_record_t VALUES ('', 56, 'N', '', '')")
            connection.exec_driver_sql(
                "INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, action, created_by, updated_by) "
                "SELECT '', 'model', model_id::text, 'all', 'use', '', '' FROM model_record_t WHERE delete_flag = 'N'"
            )
            cleanup = MODEL_CLEANUP.read_text(encoding="utf-8").replace("nexent.", f"{schema}.")
            # A prior deployment may have had working global defaults before
            # the first tenant-aware rollout. Its ledger timestamp can be refreshed.
            connection.exec_driver_sql(
                "INSERT INTO schema_migrations (migration_id) VALUES ('v2.9.1_023_permission_evolution.sql')"
            )
            connection.exec_driver_sql("INSERT INTO model_record_t VALUES ('a', 57, 'N', '', '', now() - interval '3 days')")
            old_default = (
                "INSERT INTO resource_grant_t "
                "(tenant_id, resource_type, resource_id, scope, action, created_by, updated_by, create_time) "
                "VALUES ('', 'model', '57', 'all', 'use', '', '', now() - interval '2 days')"
            )
            connection.exec_driver_sql(old_default)
            connection.exec_driver_sql(cleanup)
            preserved = [
                ("a", "model", "51", "groups", 2, "use", ""),
                ("", "model", "56", "all", None, "use", ""),
            ]
            assert [row for row in _grant_rows(connection) if row[1] == "model"] == [
                *preserved, ("a", "model", "57", "all", None, "use", ""),
            ]
            connection.exec_driver_sql("INSERT INTO schema_migrations (migration_id) VALUES (%s)", (MODEL_CLEANUP.name,))
            connection.exec_driver_sql("DELETE FROM resource_grant_t WHERE resource_type = 'model' AND resource_id = '57'")
            connection.exec_driver_sql(old_default)
            connection.exec_driver_sql(cleanup)
            assert [row for row in _grant_rows(connection) if row[1] == "model"] == preserved
    finally:
        engine.dispose()


def _grant_rows(connection):
    return connection.exec_driver_sql(
        "SELECT tenant_id, resource_type, resource_id, scope, group_id, action, created_by "
        "FROM resource_grant_t ORDER BY resource_type, resource_id, group_id"
    ).all()


def _seed_legacy_resources(connection):
    connection.exec_driver_sql("""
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
            ('a', 'aidp', NULL, 'aidp-owner', 'READ_ONLY', '[1, "1", 3, 4]', 'N'),
            ('a', 'malformed', 'aidp-owner', 'aidp-owner', 'EDIT', '{"group": 1}', 'N');

        CREATE TABLE ag_tenant_agent_t (
            tenant_id text, agent_id integer, created_by text, ingroup_permission text, group_ids text, delete_flag text
        );
        INSERT INTO ag_tenant_agent_t VALUES ('a', 21, 'agent-owner', 'EDIT', '1', 'N');
        CREATE TABLE ag_skill_info_t (
            tenant_id text, skill_id integer, created_by text, ingroup_permission text, group_ids text, delete_flag text
        );
        INSERT INTO ag_skill_info_t VALUES ('a', 41, 'skill-owner', 'EDIT', '2', 'N');

        CREATE TABLE mcp_record_t (
            tenant_id text, mcp_id integer, created_by text, user_id text,
            ingroup_permission text, group_ids text, delete_flag text
        );
        INSERT INTO mcp_record_t VALUES
            ('a', 31, NULL, 'public-owner', 'PRIVATE', NULL, 'N'),
            ('a', 32, 'mcp-owner', NULL, 'READ_ONLY', '2', 'N'),
            ('a', 33, 'mcp-owner', NULL, 'EDIT', '3', 'N');
        CREATE TABLE mcp_market_record_t (group_ids text, ingroup_permission text);
        INSERT INTO mcp_market_record_t VALUES ('1', 'EDIT');

        CREATE TABLE schema_migrations (migration_id text PRIMARY KEY, executed_at timestamptz DEFAULT now());
        CREATE TABLE model_record_t (
            tenant_id text, model_id integer, delete_flag text, created_by text, updated_by text,
            create_time timestamp DEFAULT now()
        );
        INSERT INTO model_record_t VALUES
            ('a', 51, 'N', 'existing-owner', 'existing-owner'), ('a', 52, 'Y', 'deleted-owner', 'deleted-owner');
    """)
