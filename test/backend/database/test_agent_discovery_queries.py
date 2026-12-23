# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from permission.authorization.grants import GrantAction
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from permission.authorization.agent_debug import resolve_agent_grants
from management.db.agent import repository, version
from infrastructure.rdb.agent_record import AgentInfo
from test.common.agent_grants import AgentGrants


@pytest.fixture
def catalog(mocker):
    engine = create_engine(
        "sqlite://",
        execution_options={"schema_translate_map": {AgentInfo.__table__.schema: None}},
    )
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE ag_tenant_agent_t ("
            "agent_id INTEGER, tenant_id TEXT, version_no INTEGER, name TEXT, display_name TEXT, "
            "create_time TIMESTAMP DEFAULT '2026-01-01 00:00:00', created_by TEXT, group_ids TEXT, "
            "enabled BOOLEAN, delete_flag TEXT, current_version_no INTEGER, agent_origin TEXT, "
            "system_key TEXT, is_main_agent BOOLEAN, model_ids TEXT, author TEXT, "
            "description TEXT, is_new BOOLEAN)"
        ))
        connection.execute(text(
            "INSERT INTO ag_tenant_agent_t (agent_id, tenant_id, version_no, name, "
            "enabled, delete_flag, current_version_no, agent_origin, system_key, author, description, is_new) VALUES "
            "(1, 'tenant', 0, 'Draft One', 1, 'N', 2, 'USER', NULL, NULL, 'Draft', 0), "
            "(1, 'tenant', 1, 'Previous One', 1, 'N', NULL, 'USER', NULL, 'A', 'Previous', 0), "
            "(1, 'tenant', 2, 'Published One', 1, 'N', NULL, 'USER', NULL, 'A', 'Published', 1), "
            "(2, 'tenant', 0, 'Draft Two', 1, 'N', 1, 'USER', '', NULL, 'Draft', 0), "
            "(2, 'tenant', 1, 'Deleted Snapshot', 1, 'Y', NULL, 'USER', NULL, 'B', 'Deleted', 0), "
            "(3, 'tenant', 0, 'Disabled', 0, 'N', 1, 'USER', NULL, NULL, NULL, 0), "
            "(4, 'tenant', 0, 'System', 1, 'N', 1, 'SYSTEM', NULL, NULL, NULL, 0), "
            "(5, 'tenant', 0, 'Reserved', 1, 'N', 1, 'USER', 'system-key', NULL, NULL, 0), "
            "(6, 'tenant', 0, 'Unpublished', 1, 'N', NULL, 'USER', NULL, NULL, NULL, 0), "
            "(7, 'tenant', 0, 'Deleted', 1, 'Y', 1, 'USER', NULL, NULL, NULL, 0), "
            "(8, 'other', 0, 'Another Tenant', 1, 'N', 1, 'USER', NULL, NULL, NULL, 0), "
            "(8, 'other', 1, 'Another Snapshot', 1, 'N', NULL, 'USER', NULL, 'C', 'Other', 0)"
        ))
        connection.execute(text(
            "CREATE TABLE ag_tenant_agent_version_t (tenant_id TEXT, agent_id INTEGER, version_no INTEGER, delete_flag TEXT)"
        ))
        connection.execute(text(
            "INSERT INTO ag_tenant_agent_version_t VALUES "
            "('tenant', 1, 1, 'N'), ('tenant', 1, 2, 'N'), ('tenant', 1, 3, 'Y'), ('other', 1, 4, 'N')"
        ))
        connection.execute(text(
            "UPDATE ag_tenant_agent_t SET created_by = 'author-' || agent_id WHERE version_no = 0"
        ))

    @contextmanager
    def session():
        with Session(engine) as active:
            yield active

    mocker.patch.object(repository, "get_db_session", session)
    mocker.patch.object(version, "get_db_session", session)
    yield
    engine.dispose()


def test_discovery_candidates_are_published_visible_drafts_with_stable_order(catalog):
    rows = repository.query_published_discovery_candidates("tenant")
    assert [(row["agent_id"], row["current_version_no"]) for row in rows] == [(2, 1), (1, 2)]
    assert "description" not in rows[0]


def test_discovery_candidates_carry_the_tenant_and_creator_the_grant_resolver_reads(catalog):
    """The Agent grant resolver reads a row's grants under the tenant it names.

    Rows without ``tenant_id`` left group members without their granted
    Agents on the chat discovery page.
    """
    rows = repository.query_published_discovery_candidates("tenant")
    assert [(row["tenant_id"], row["created_by"]) for row in rows] == [
        ("tenant", "author-2"), ("tenant", "author-1"),
    ]


def test_discovery_candidates_resolve_the_grants_of_group_members(catalog, mocker):
    """A group member is granted the Agents of that group as the discovery page resolves them."""
    grants = AgentGrants(mocker)
    grants.grant(2, GrantAction.VIEW, tenant_id="tenant")
    rows = repository.query_published_discovery_candidates("tenant")

    assert resolve_agent_grants(rows, user_id="reader", user_role="USER") == {1: None, 2: GrantAction.VIEW}


def test_version_numbers_are_scoped_and_ordered_for_fallback(catalog):
    assert version.query_version_lists([1], "tenant", numbers_only=True) == {
        1: [{"agent_id": 1, "version_no": 2}, {"agent_id": 1, "version_no": 1}]
    }


@pytest.mark.parametrize("include_search_fields", [False, True])
def test_discovery_reads_only_the_requested_publication_and_optional_search_fields(catalog, include_search_fields):
    rows = version.query_published_discovery_snapshots(
        {1: 2, 2: 1, 8: 1}, "tenant", include_search_fields=include_search_fields,
    )
    assert list(rows) == [1]
    assert rows[1]["name"] == "Published One"
    assert ("description" in rows[1]) is include_search_fields
    if include_search_fields:
        assert rows[1]["description"] == "Published"
        assert rows[1]["author"] == "A"


def test_card_projection_reads_exact_page_keys(catalog):
    cards = version.query_published_discovery_cards([
        ("tenant", 1, 2), ("tenant", 2, 1), ("tenant", 8, 1),
    ])
    assert list(cards) == [("tenant", 1)]
    assert cards[("tenant", 1)]["description"] == "Published"
    assert cards[("tenant", 1)]["is_new"] is True


def test_empty_discovery_queries_skip_connecting(mocker):
    session = mocker.patch.object(version, "get_db_session")
    assert version.query_version_lists([], "tenant", numbers_only=True) == {}
    assert version.query_published_discovery_snapshots({}, "tenant", include_search_fields=False) == {}
    assert version.query_published_discovery_cards([]) == {}
    session.assert_not_called()
