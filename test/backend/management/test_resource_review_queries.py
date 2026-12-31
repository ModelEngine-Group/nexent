# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Authorized review SQL keeps search, pagination and locking scopes intact."""

from unittest.mock import MagicMock
from types import SimpleNamespace

import pytest
from contracts.system.review import ReviewListQuery
from sqlalchemy import JSON, Column, Integer, MetaData, String, Table, create_engine
from management.db.repository import reviews as queries
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session


def compiled(statement):
    return statement.compile(dialect=postgresql.dialect())


@pytest.mark.parametrize("kind", ["agent", "skill", "mcp"])
def test_only_current_live_approval_is_actionable_even_if_newer_review_is_off_page(kind):
    reviews = queries.ResourceReview
    model, key, tenant, status, source = queries.REVIEW_MODELS[kind]
    owner = "user_id" if kind == "mcp" else "publisher_user_id"
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {reviews.__table__.schema: None}})
    schema = MetaData()
    history = Table(
        reviews.__tablename__, schema, Column("review_id", Integer, primary_key=True),
        Column("resource_type", String), Column("tenant_id", String), Column("repository_id", Integer),
        Column("source_resource_id", Integer), Column("version_no", Integer), Column("reviewed_at", Integer),
        Column("delete_flag", String), Column("review_status", String),
    )
    listing = Table(
        model.__tablename__, schema, Column(key, Integer, primary_key=True), Column(tenant, String),
        Column(status, String), Column(source, Integer), Column(owner, String), Column("version_no", Integer),
        Column("delete_flag", String), Column("skill_info_json", JSON),
    )
    schema.create_all(engine)
    with Session(engine) as session:
        session.execute(listing.insert(), {
            key: 9, tenant: "tenant", status: "shared", source: 3, owner: "publisher",
            "version_no": 1, "delete_flag": "N", "skill_info_json": {"created_by": "creator"},
        })
        row = dict(resource_type=kind, tenant_id="tenant", repository_id=9, source_resource_id=3,
                   version_no=1, reviewed_at=1, delete_flag="N", review_status="approved")
        session.execute(history.insert(), [{**row, "review_id": i} for i in (1, 2)])
        old, current = [SimpleNamespace(review_id=i, **row) for i in (1, 2)]
        assert queries.current_listing_owners(session, [old]) == {}
        assert queries.current_listing_owners(session, [old, current], for_update=True) == {
            2: "creator" if kind == "skill" else "publisher"
        }
        for field, value in [(status, "not_shared"), (source, 4), (tenant, "other"), ("delete_flag", "Y")]:
            session.execute(listing.update().values({status: "shared", source: 3, tenant: "tenant", field: value}))
            assert queries.current_listing_owners(session, [current]) == {}
    engine.dispose()


@pytest.mark.parametrize("filtered", [True, False])
def test_list_counts_and_pages_share_authorized_filters(filtered):
    session = MagicMock()
    session.scalar.return_value = 31 if filtered else None
    session.scalars.return_value.all.return_value = ["row"] if filtered else []
    query = (
        ReviewListQuery(type="skill", status="rejected", search="100%_match", page=3, page_size=10)
        if filtered
        else ReviewListQuery()
    )
    rows, total = queries.list_reviews(session, "user", "tenant", "DEV", query)
    count = compiled(session.scalar.call_args.args[0])
    page = compiled(session.scalars.call_args.args[0])
    for statement in (count, page):
        values = list(statement.params.values())
        assert "tenant" in values and "user" in values
        assert "tenant_id" in str(statement)
        assert "delete_flag" in str(statement)
        if filtered:
            assert "rejected" in values
            assert any(isinstance(value, str) and "/%" in value and "/_" in value for value in values)
            assert "resource_snapshot" in str(statement)
    assert total == (31 if filtered else 0)
    assert rows == (["row"] if filtered else [])
    assert "submitted_at DESC" in str(page) and "review_id DESC" in str(page)
    if filtered:
        assert 20 in page.params.values() and 10 in page.params.values()


@pytest.mark.parametrize("lock", [True, False])
def test_get_scopes_bigint_identity_and_optional_lock(lock):
    session = MagicMock()
    session.scalar.return_value = "visible"
    assert queries.get_review(session, 9007199254740993, "u", "t", "DEV", for_update=lock) == "visible"
    statement = session.scalar.call_args.args[0]
    sql = compiled(statement)
    assert 9007199254740993 in sql.params.values()
    assert "u" in sql.params.values() and "t" in sql.params.values()
    assert "tenant_id" in str(sql)
    assert ("FOR UPDATE" in str(sql)) is lock
    assert statement.get_execution_options().get("populate_existing", False) is lock
