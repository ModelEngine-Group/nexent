# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from infrastructure.rdb import agent_snapshot_records
from management.db.agent import knowledge, repository, version
from management.db.models import AgentInfo, AgentRelation, SkillInfo, SkillInstance, SkillToolRelation, ToolInfo, ToolInstance
from management.db.skill import repository as skill_repository
from management.db.tool import repository as tool_repository
from management.services.knowledge_base import scope


@pytest.fixture
def published_catalog(mocker):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {AgentInfo.__table__.schema: None}})
    roots = dict.fromkeys(range(100, 234), 1)
    with engine.begin() as connection:
        for model in (AgentInfo, AgentRelation, ToolInfo, ToolInstance, SkillInfo, SkillInstance, SkillToolRelation):
            table = model.__table__
            columns = ", ".join(f'"{column.name}"' for column in table.columns)
            connection.execute(text(f"CREATE TABLE {table.name} ({columns})"))
        connection.execute(text(
            "INSERT INTO ag_tenant_agent_t (agent_id, version_no, tenant_id, delete_flag)"
            " VALUES (:id, 1, 'tenant', 'N')"
        ), [{"id": agent_id} for agent_id in roots])
        connection.execute(text(
            "INSERT INTO ag_tenant_agent_t (agent_id, version_no, tenant_id, delete_flag, current_version_no)"
            " VALUES (7, 0, :asset, 'N', 4), (7, 2, :asset, 'N', NULL), (7, 4, :asset, 'N', NULL)"
        ), {"asset": ASSET_OWNER_TENANT_ID})
        connection.execute(text(
            "INSERT INTO ag_agent_relation_t "
            "(relation_id, parent_agent_id, version_no, tenant_id, delete_flag,"
            " selected_agent_id, selected_agent_version_no)"
            " VALUES (:id * 4, :id, 1, 'tenant', 'N', 7, 2), (:id * 4 + 1, :id, 1, 'tenant', 'N', 7, NULL),"
            " (:id * 4 + 2, :id, 1, 'other', 'N', 99, 1), (:id * 4 + 3, :id, 1, 'tenant', 'Y', 99, 1)"
        ), [{"id": agent_id} for agent_id in roots])
        connection.execute(text(
            "INSERT INTO ag_tool_info_t (tool_id, name, class_name, params, delete_flag)"
            " VALUES (1, 'local_search', :local, '[]', 'N'), (2, 'aidp_search', :aidp, '[]', 'N')"
        ), {"local": scope.LOCAL_TOOL_CLASS, "aidp": scope.AIDP_TOOL_CLASS})
        connection.execute(text(
            "INSERT INTO ag_tool_instance_t (tool_instance_id, agent_id, version_no, tenant_id, delete_flag, enabled, tool_id)"
            " VALUES (1, 7, 2, :asset, 'N', 1, 1), (2, 7, 2, 'tenant', 'N', 0, 99)"
        ), {"asset": ASSET_OWNER_TENANT_ID})
        connection.execute(text(
            "INSERT INTO ag_skill_info_t (skill_id, tenant_id, skill_name, delete_flag)"
            " VALUES (42, :asset, 'aidp_skill', 'N')"
        ), {"asset": ASSET_OWNER_TENANT_ID})
        connection.execute(text(
            "INSERT INTO ag_skill_instance_t (skill_instance_id, agent_id, version_no, tenant_id, delete_flag, enabled, skill_id)"
            " VALUES (1, 7, 4, :asset, 'N', 1, 42)"
        ), {"asset": ASSET_OWNER_TENANT_ID})
        connection.execute(text("INSERT INTO ag_skill_tools_rel_t (rel_id, skill_id, tool_id) VALUES (1, 42, 2)"))

    @contextmanager
    def session():
        with Session(engine) as active:
            yield active

    for module in (knowledge, repository, version, skill_repository, tool_repository, agent_snapshot_records):
        mocker.patch.object(module, "get_db_session", session)
    queries = []

    @event.listens_for(engine, "before_cursor_execute")
    def record_query(_connection, _cursor, statement, _parameters, _context, _executemany):
        queries.append(statement)

    yield roots, queries
    engine.dispose()


def test_published_knowledge_sql_counts_follow_graph_depth_not_root_count(published_catalog):
    roots, queries = published_catalog
    expected = scope.get_agent_knowledge_sources(100, "tenant", 1)
    legacy_query_count = len(queries)
    assert expected == {"local": True, "aidp": True}

    queries.clear()
    assert scope.get_published_knowledge_sources({100: 1}, "tenant") == {100: expected}
    one_root_count = len(queries)

    queries.clear()
    assert scope.get_published_knowledge_sources(roots, "tenant") == dict.fromkeys(roots, expected)
    assert len(queries) == one_root_count < legacy_query_count


def test_published_knowledge_skips_relation_read_when_descendant_versions_are_missing(published_catalog):
    _, queries = published_catalog

    assert knowledge.query_knowledge_source_relations({(7, 3), (99, 1)}, "tenant", set()) == {
        (7, 3): None, (99, 1): None,
    }
    assert len(queries) == 1


def test_published_knowledge_skips_skill_definition_reads_without_bindings(published_catalog):
    _, queries = published_catalog

    assert scope.get_published_knowledge_sources({7: 2}, "tenant") == {7: {"local": True, "aidp": False}}
    assert any("ag_skill_instance_t" in query for query in queries)
    assert not any("ag_skill_info_t" in query or "ag_skill_tools_rel_t" in query for query in queries)
