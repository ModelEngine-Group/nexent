# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the repository filters with separate viewer and publisher tag libraries."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from contracts.system.tag import TagAssignmentFilter
from management.db.mcp.market import _apply_tag_predicates
from management.db.models import McpMarketRecord
from management.db.tag.repository import TagManagementDB


@pytest.fixture
def shared_db(monkeypatch):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"nexent": None}})
    with engine.begin() as conn:
        conn.connection.driver_connection.executescript("""
            CREATE TABLE tag_bucket (tenant_id, bucket_id, bucket_key, status DEFAULT 'active', delete_flag DEFAULT 'N');
            CREATE TABLE tag_definition (tenant_id, bucket_id, definition_id, normalized_name,
                selection_mode, status DEFAULT 'active', delete_flag DEFAULT 'N');
            CREATE TABLE tag_value (tenant_id, definition_id, value_id, normalized_value,
                status DEFAULT 'active', delete_flag DEFAULT 'N');
            CREATE TABLE resource_tag_assignment (tenant_id, resource_type, resource_id, definition_id,
                value_id, status DEFAULT 'active', delete_flag DEFAULT 'N');
            CREATE TABLE mcp_market_record_t (tenant_id, source_mcp_id INTEGER, mcp_name);
            INSERT INTO tag_bucket (tenant_id, bucket_id, bucket_key) VALUES
                ('a', 1, 'default_resource'), ('b', 2, 'default_resource'), ('b', 3, 'knowledge_content');
            INSERT INTO tag_definition (tenant_id, bucket_id, definition_id, normalized_name, selection_mode) VALUES
                ('a', 1, 10, 'industry', 'multi_select'), ('a', 1, 11, 'featured', 'no_value'),
                ('b', 2, 20, 'industry', 'single_select'), ('b', 2, 21, 'featured', 'no_value'),
                ('b', 2, 22, 'customer', 'multi_select'), ('b', 3, 23, 'industry', 'multi_select');
            INSERT INTO tag_value (tenant_id, definition_id, value_id, normalized_value) VALUES
                ('a', 10, 100, 'ai'), ('a', 10, 101, 'finance'), ('a', 11, 110, '__no_value__'),
                ('b', 20, 200, 'finance'), ('b', 20, 201, 'medical'), ('b', 21, 210, '__no_value__'),
                ('b', 22, 220, 'finance'), ('b', 23, 230, 'finance');
            INSERT INTO mcp_market_record_t VALUES ('a', 1, 'same'), ('b', 1, 'same'), ('b', 2, 'other');
        """)
        for kind in ("mcp_service", "agent", "skill"):
            conn.exec_driver_sql(
                "INSERT INTO resource_tag_assignment (tenant_id, resource_type, resource_id, definition_id, value_id) "
                "VALUES (?, ?, ?, ?, ?)",
                [(tenant, kind, rid, dimension, value) for tenant, rid, dimension, value in [
                    ("a", "1", 10, 100), ("b", "1", 20, 200), ("b", "1", 21, 210),
                    ("b", "2", 20, 201), ("b", "3", 22, 220), ("b", "4", 23, 230),
                ]],
            )
    monkeypatch.setattr("management.db.tag.repository.get_db_session", lambda: Session(engine))
    yield engine
    engine.dispose()


INDUSTRY = TagAssignmentFilter(definition_id=10, value_ids=[100, 101])
FEATURED = TagAssignmentFilter(definition_id=11, value_ids=[110])


@pytest.mark.parametrize("kind", ["agent", "skill"])
def test_shared_filters_resolve_ids_only_in_viewer_library(shared_db, kind):
    def match(filters, viewer="a", ids=("1", "2", "3", "4")):
        return TagManagementDB.filter_authorized_resource_ids(
            "b", kind, list(ids), filters, predicate_tenant_id=viewer
        )

    assert match([INDUSTRY]) == ["1"]
    assert match([INDUSTRY, FEATURED]) == ["1"]
    assert match([INDUSTRY], viewer=None) == []
    assert match([INDUSTRY], ids=("2",)) == []
    assert match([TagAssignmentFilter(definition_id=20, value_ids=[200])]) == []
    assert match([TagAssignmentFilter(definition_id=10, value_ids=[110])]) == []


def test_shared_mcp_matching_precedes_count_and_pagination(shared_db):
    with Session(shared_db) as session:
        query = session.query(McpMarketRecord.tenant_id, McpMarketRecord.source_mcp_id)
        assert _apply_tag_predicates(query, [INDUSTRY]).all() == [("a", 1)]
        shared = _apply_tag_predicates(query, [INDUSTRY], "a").order_by(McpMarketRecord.tenant_id)
        assert shared.count() == 2
        assert shared.offset(1).limit(1).all() == [("b", 1)]
        assert _apply_tag_predicates(query, [INDUSTRY, FEATURED], "a").all() == [("b", 1)]


@pytest.mark.parametrize("change", [
    "UPDATE tag_value SET status='disabled' WHERE value_id=200",
    "UPDATE tag_definition SET delete_flag='Y' WHERE definition_id=20",
    "UPDATE tag_bucket SET status='disabled' WHERE bucket_id=1",
    "UPDATE resource_tag_assignment SET status='disabled' WHERE tenant_id='b'",
    "UPDATE tag_value SET delete_flag='Y' WHERE value_id=101",
    "UPDATE tag_definition SET selection_mode='multi_select' WHERE definition_id=21",
])
def test_shared_tags_require_active_matching_dimensions_and_values(shared_db, change):
    with shared_db.begin() as conn:
        conn.exec_driver_sql(change)
    assert TagManagementDB.filter_authorized_resource_ids(
        "b", "agent", ["1"], [INDUSTRY, FEATURED], predicate_tenant_id="a"
    ) == []
