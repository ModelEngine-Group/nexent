# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from shared.postgres import migrated_database, postgres_url, run_migrations_for_engine

PRE_PERMISSION_REVISION = "45254a753911d6b0056bf6f282bb784ee987710a^"
PRE_ACTIVATION_REVISION = "399266735e2375e3b68e11eb568e55ffba492a90^"


@pytest.mark.case_id("SCHEMA-MIGRATION-D5-012")
@pytest.mark.stage("D5")
@pytest.mark.parametrize("rollout", ["develop", "fresh", "gap", "cascade", "unknown_checksum", "public_to_group"])
def test_resource_grant_upgrade(rollout):
    with migrated_database(revision=PRE_PERMISSION_REVISION) as target:
        engine = create_engine(postgres_url(database=target.database), hide_parameters=True)
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql("SET search_path TO nexent,public")
                _seed_legacy_resources(connection)
                if rollout == "gap":
                    # The legacy importer combined groups and actions across all versions.
                    connection.exec_driver_sql("""
                        INSERT INTO ag_tenant_agent_t (tenant_id,agent_id,created_by,ingroup_permission,group_ids,delete_flag,version_no) VALUES
                            ('a', 21, 'agent-owner', 'EDIT', '1,2', 'N', 1),
                            ('a', 22, 'agent-owner', 'PRIVATE', '', 'N', 0),
                            ('a', 22, 'agent-owner', 'EDIT', '2', 'N', 1),
                            ('a', 23, 'agent-owner', 'EDIT', '2', 'N', 1);
                    """)
                _upgrade(connection, revision=PRE_ACTIVATION_REVISION)
                if rollout == "fresh":
                    assert not [row for row in _grant_rows(connection) if row[1] == "mcp"]
                else:
                    # Retained rows from the old public-default behavior are fixture data,
                    # not an independently executed permission migration or a fake ledger.
                    connection.exec_driver_sql("""
                        INSERT INTO resource_grant_t (tenant_id,resource_type,resource_id,scope,action,created_by,updated_by)
                        VALUES ('a','mcp','37','all','edit','owner','owner'),
                               ('a','mcp','38','all','edit','owner','owner'),
                               ('a','mcp','39','all','edit','owner','owner');
                    """)
                _seed_develop_changes(connection)
                if rollout == "unknown_checksum":
                    connection.exec_driver_sql("UPDATE schema_migrations SET checksum = 'repackaged' WHERE migration_id = (SELECT migration_id FROM schema_migrations WHERE migration_id LIKE 'v%%' ORDER BY executed_at DESC LIMIT 1)")
                if rollout == "cascade":
                    _upgrade(connection)
                    _upgrade(connection, replay=True)
                    assert not connection.exec_driver_sql(
                        "SELECT 1 FROM resource_grant_t WHERE resource_id = '55' AND delete_flag = 'N'"
                    ).first()
                if rollout == "public_to_group":
                    connection.exec_driver_sql("UPDATE mcp_record_t SET group_ids = '2' WHERE mcp_id = 31")
                    _upgrade(connection)
                    assert [row[3:6] for row in _grant_rows(connection) if row[1:3] == ("mcp", "31")] == [
                        ("groups", 2, "view"),
                    ]
                    _check_manual_sharing(connection)
                    return
                if rollout == "gap":
                    _check_gap(connection)
                    return
                _upgrade(connection)

                expected = [
                    ("a", "agent", "21", "groups", 1, "edit", "agent-owner"),
                    ("a", "aidp_kb", "aidp", "groups", 1, "view", "aidp-owner"),
                    ("a", "kb", "shared", "groups", 1, "edit", "kb-owner"),
                    ("a", "mcp", "31", "all", None, "edit", "public-owner"),
                    ("a", "mcp", "32", "groups", 2, "view", "mcp-owner"),
                    ("a", "model", "51", "all", None, "use", ""),
                    ("a", "model", "52", "groups", 2, "use", "owner"),
                ]
                expected.append(("a", "model", "53", "all", None, "use", "model-owner"))
                expected.extend([
                    ("", "model", "56", "all", None, "use", ""),
                    ("a", "skill", "41", "groups", 2, "edit", "skill-owner"),
                ])
                assert _grant_rows(connection) == expected
                refreshed = {("mcp", "31"), ("aidp_kb", "aidp")}
                refreshed.add(("model", "51"))
                for kind, key, creator, updater, updated_now, valid in connection.exec_driver_sql("""
                    SELECT resource_type, resource_id, created_by, updated_by, update_time > CURRENT_TIMESTAMP - interval '5 minutes',
                           delete_flag = 'N' AND create_time IS NOT NULL AND update_time IS NOT NULL
                    FROM resource_grant_t WHERE delete_flag = 'N'
                """):
                    assert valid
                    if (kind, key) in refreshed or kind != "model":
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
                    UPDATE schema_migrations SET checksum = 'complete-tree-repackaged' WHERE migration_id LIKE 'v%%';
                """)
                _upgrade(connection)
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
                _upgrade(connection)
                assert _grant_rows(connection) == [
                    row for row in expected if row[1] != "kb" and row[2] not in ("51", "53")
                ]
                assert connection.exec_driver_sql("""
                    SELECT count(*) FROM resource_grant_t WHERE resource_type = 'model'
                    AND resource_id IN ('51', '53') AND tenant_id = '' AND delete_flag = 'Y'
                    AND updated_by = 'migration:resource-grants'
                """).scalar_one() >= 2
                connection.exec_driver_sql(
                    "DELETE FROM resource_grant_t WHERE resource_type = 'model' AND resource_id = '56'"
                )
                _check_mcp_replay(connection)
                assert not any(row[1] == "model" and row[2] in ("51", "53", "55", "56") for row in _grant_rows(connection))
        finally:
            engine.dispose()


def _check_gap(connection):
    # Changes after the legacy migration was recorded, before explicit grants became authoritative.
    connection.exec_driver_sql("""
        -- Retained legacy group grants are controlled data, not a replacement ledger.
        INSERT INTO resource_grant_t
            (tenant_id,resource_type,resource_id,scope,group_id,action,created_by,updated_by)
        SELECT 'a','agent',resource_id,'groups',group_id,'edit','agent-owner','agent-owner'
        FROM (VALUES ('21',1),('21',2),('22',2),('23',2)) AS stale(resource_id,group_id)
        WHERE NOT EXISTS (SELECT 1 FROM resource_grant_t existing
                          WHERE existing.tenant_id='a' AND existing.resource_type='agent'
                            AND existing.resource_id=stale.resource_id AND existing.group_id=stale.group_id);
        INSERT INTO knowledge_record_t (tenant_id,index_name,created_by,ingroup_permission,group_ids,delete_flag) VALUES ('a', 'new', 'owner', 'READ_ONLY', '1,1,3,4', 'N');
        UPDATE knowledge_record_t SET ingroup_permission = 'PRIVATE' WHERE index_name = 'shared';
        UPDATE aidp_kb_permission_t SET group_ids = '[2]', ingroup_permission = 'EDIT' WHERE kb_id = 'aidp';
        UPDATE ag_tenant_agent_t SET ingroup_permission = 'READ_ONLY' WHERE agent_id = 21 AND version_no = 0;
        UPDATE ag_skill_info_t SET delete_flag = 'Y' WHERE skill_id = 41;
        UPDATE mcp_record_t SET group_ids = '', ingroup_permission = 'PRIVATE' WHERE mcp_id = 31;
        INSERT INTO mcp_record_t (tenant_id,mcp_id,created_by,user_id,ingroup_permission,group_ids,delete_flag) VALUES ('a', 40, 'owner', 'owner', 'READ_ONLY', NULL, 'N');
    """)
    _upgrade(connection)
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
        _upgrade(connection)
        _upgrade(connection)
        assert _grant_rows(connection) == current


def _check_mcp_replay(connection):
    connection.exec_driver_sql("""
        UPDATE mcp_record_t SET group_ids = '', ingroup_permission = 'PRIVATE' WHERE mcp_id = 32;
        DELETE FROM resource_grant_t WHERE resource_type = 'mcp' AND resource_id = '32';
        INSERT INTO mcp_record_t (tenant_id,mcp_id,created_by,user_id,ingroup_permission,group_ids,delete_flag) VALUES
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
        _upgrade(connection)
        _upgrade(connection)
        assert [row for row in _grant_rows(connection) if row[1] == "mcp"] == [
            ("a", "mcp", "31", "all", None, "edit", "public-owner"),
            ("a", "mcp", "35", "all", None, "view", "owner"),
            ("a", "mcp", "36", "groups", 2, "view", "owner"),
        ]


def _upgrade(connection, *, revision=None, replay=None):
    if replay is None:
        replay = revision is None and connection.exec_driver_sql(
            "SELECT EXISTS (SELECT 1 FROM nexent.schema_migrations "
            "WHERE migration_id='__once_tenant_resource_grants_v1')"
        ).scalar_one()
    connection.commit()
    run_migrations_for_engine(connection.engine, revision=revision, replay=replay)
    connection.exec_driver_sql("SET search_path TO nexent,public")


def _check_manual_sharing(connection):
    connection.exec_driver_sql("""
        UPDATE resource_grant_t SET delete_flag = 'Y' WHERE resource_type = 'mcp' AND resource_id = '31';
        INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, action, created_by, updated_by)
        VALUES ('a', 'mcp', '31', 'all', 'edit', 'admin', 'admin');
    """)
    current = _grant_rows(connection)
    for _ in range(2):
        _upgrade(connection)
        _upgrade(connection)
        assert _grant_rows(connection) == current


def _seed_develop_changes(connection):
    connection.exec_driver_sql("""
        UPDATE resource_grant_t SET update_time = now() - interval '1 day'
            WHERE resource_id IN ('51', '31', 'aidp');
        UPDATE resource_grant_t SET create_time = now() - interval '2 days'
            WHERE resource_id = '51' OR resource_type = 'mcp';
        INSERT INTO resource_grant_t (tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by)
            VALUES ('a', 'model', '52', 'groups', 2, 'use', 'owner', 'owner');
        INSERT INTO model_record_t (tenant_id,model_id,delete_flag,created_by,updated_by) VALUES
            ('a', 53, 'N', 'model-owner', 'model-owner'), ('a', 54, 'Y', 'deleted-owner', 'deleted-owner');
        UPDATE resource_grant_t SET delete_flag = 'Y' WHERE resource_type = 'model' AND resource_id = '55';
    """)


def _grant_rows(connection):
    return connection.exec_driver_sql(
        "SELECT tenant_id, resource_type, resource_id, scope, group_id, action, created_by "
        "FROM resource_grant_t WHERE delete_flag = 'N' ORDER BY resource_type, resource_id, group_id"
    ).all()


def _seed_legacy_resources(connection):
    connection.exec_driver_sql("""
        TRUNCATE tenant_group_info_t, knowledge_record_t, aidp_kb_permission_t,
                 ag_tenant_agent_t, ag_skill_info_t, mcp_record_t, mcp_market_record_t,
                 model_record_t;
        ALTER TABLE tenant_group_info_t ALTER COLUMN group_name SET DEFAULT 'fixture-group';
        ALTER TABLE ag_skill_info_t ALTER COLUMN skill_name SET DEFAULT 'fixture-skill';
        ALTER TABLE model_record_t ALTER COLUMN model_name SET DEFAULT 'fixture-model';
        ALTER TABLE mcp_market_record_t ALTER COLUMN mcp_name SET DEFAULT 'fixture-mcp';
        ALTER TABLE mcp_market_record_t ALTER COLUMN mcp_server SET DEFAULT 'https://fixture.invalid';
        ALTER TABLE mcp_market_record_t ALTER COLUMN tenant_id SET DEFAULT 'a';
        ALTER TABLE mcp_market_record_t ALTER COLUMN user_id SET DEFAULT 'owner';
        INSERT INTO tenant_group_info_t (group_id,tenant_id,delete_flag) VALUES (1, 'a', 'N'), (2, 'a', 'N'), (3, 'b', 'N'), (4, 'a', 'Y');
        SELECT setval(pg_get_serial_sequence('nexent.tenant_group_info_t','group_id'),4);

        INSERT INTO knowledge_record_t (tenant_id,index_name,created_by,ingroup_permission,group_ids,delete_flag) VALUES
            ('a', 'shared', 'kb-owner', 'EDIT', ' 1,001,3,4,99,garbage', 'N'),
            ('a', 'private', 'kb-owner', 'PRIVATE', '1', 'N'),
            ('a', 'deleted', 'kb-owner', 'EDIT', '1', 'Y'),
            ('a', 'personal', 'kb-owner', 'READ_ONLY', '', 'N');

        INSERT INTO aidp_kb_permission_t (tenant_id,kb_id,created_by,owner_user_id,ingroup_permission,group_ids,delete_flag) VALUES
            ('a', 'aidp', '', 'aidp-owner', 'READ_ONLY', '[1, "1", 3, 4]', 'N'),
            ('a', 'malformed', 'aidp-owner', 'aidp-owner', 'EDIT', '{"group": 1}', 'N');

        INSERT INTO ag_tenant_agent_t (tenant_id,agent_id,created_by,ingroup_permission,group_ids,delete_flag,version_no) VALUES ('a', 21, 'agent-owner', 'EDIT', '1', 'N', 0);
        INSERT INTO ag_skill_info_t (tenant_id,skill_id,created_by,ingroup_permission,group_ids,delete_flag) VALUES ('a', 41, 'skill-owner', 'EDIT', '2', 'N');

        INSERT INTO mcp_record_t (tenant_id,mcp_id,created_by,user_id,ingroup_permission,group_ids,delete_flag) VALUES
            ('a', 31, NULL, 'public-owner', 'READ_ONLY', NULL, 'N'),
            ('a', 37, 'owner', 'owner', 'PRIVATE', '', 'N'),
            ('a', 38, 'owner', 'owner', 'READ_ONLY', '', 'N'),
            ('a', 39, 'owner', 'owner', 'PRIVATE', NULL, 'N'),
            ('a', 32, 'mcp-owner', NULL, 'READ_ONLY', '2', 'N'),
            ('a', 33, 'mcp-owner', NULL, 'EDIT', '3', 'N');
        INSERT INTO mcp_market_record_t (group_ids,ingroup_permission) VALUES ('1', 'EDIT');

        INSERT INTO model_record_t (tenant_id,model_id,delete_flag,created_by,updated_by,create_time) VALUES
            ('a', 51, 'N', 'existing-owner', 'existing-owner', now() - interval '3 days'),
            ('a', 52, 'N', 'owner', 'owner', now() - interval '3 days'),
            ('a', 55, 'N', 'owner', 'owner', now() - interval '3 days'), ('', 56, 'N', '', '', DEFAULT);
    """)
