# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import String, and_, column, false, or_, table
from sqlalchemy.dialects.postgresql import ARRAY

from test.backend.database.test_skill_repository_db import (
    _patch_session,
    mock_session,
    repo_db,
)


@pytest.fixture
def listing(monkeypatch):
    columns = table(
        "skill_repository",
        *(column(name) for name in (
            "skill_repository_id", "publisher_tenant_id", "skill_id",
            "delete_flag", "status", "category_id",
        )),
        column("tags", ARRAY(String)),
    ).c
    monkeypatch.setattr(repo_db, "SkillRepository", columns)
    return columns


def test_lookup_locks_and_refreshes_listing_in_repository_transaction(monkeypatch, mock_session):
    session, query = mock_session
    record = SimpleNamespace(skill_id=8, payload={"skill_id": 8})
    query.filter.return_value.first.return_value = record
    _patch_session(monkeypatch, session)
    monkeypatch.setattr(repo_db, "current_repository_session", lambda: session)
    lock = MagicMock()
    monkeypatch.setattr(repo_db, "lock_repository_source", lock)
    session.attach_mock(lock, "lock_source")

    assert repo_db.get_skill_repository_by_id_and_publisher(3, "source") == {"skill_id": 8}
    assert [call[0] for call in session.mock_calls][-2:] == ["lock_source", "refresh"]
    lock.assert_called_once_with(session, "skill", "source", 8)
    session.refresh.assert_called_once_with(record)


@pytest.mark.parametrize("has_matches", [True, False])
def test_repository_filters_keep_skill_ids_scoped_to_publisher(listing, has_matches):
    query = MagicMock()
    query.filter.return_value = query
    scopes = {"source-a": [8], "source-b": [9], "source-empty": []} if has_matches else {"source-empty": []}

    repo_db._apply_skill_repository_filters(
        query, publisher_tenant_id=None, status="shared", skill_id=None,
        skill_ids=[8, 9], publisher_skill_ids=scopes, category_id=2, search=None, tag="  tools  ",
    )

    scoped_filter = or_(
        and_(listing.publisher_tenant_id == "source-a", listing.skill_id.in_([8])),
        and_(listing.publisher_tenant_id == "source-b", listing.skill_id.in_([9])),
    ) if has_matches else false()
    expected = [
        listing.delete_flag != "Y", listing.status == "shared", listing.skill_id.in_([8, 9]),
        scoped_filter, listing.category_id == 2, listing.tags.any("tools"),
    ]
    actual = [call.args[0] for call in query.filter.call_args_list]
    assert len(actual) == len(expected)
    assert all(predicate.compare(wanted) for predicate, wanted in zip(actual, expected))


@pytest.mark.parametrize("tenant_id,status", [(None, None), ("source", "shared")])
def test_list_skill_refs_returns_source_identity_with_requested_filters(
    monkeypatch, mock_session, listing, tenant_id, status,
):
    session, query = mock_session
    _patch_session(monkeypatch, session)
    query.filter.return_value = query
    query.all.return_value = [SimpleNamespace(publisher_tenant_id="source", skill_id=8)]
    expected = [listing.delete_flag != "Y"]
    if tenant_id:
        expected.extend([listing.publisher_tenant_id == tenant_id, listing.status == status])

    assert repo_db.list_skill_repository_skill_refs(tenant_id, status=status) == [
        {"publisher_tenant_id": "source", "skill_id": 8},
    ]
    session.query.assert_called_once_with(listing.publisher_tenant_id, listing.skill_id)
    actual = [call.args[0] for call in query.filter.call_args_list]
    assert len(actual) == len(expected)
    assert all(predicate.compare(wanted) for predicate, wanted in zip(actual, expected))


@pytest.mark.parametrize("tenant_id", [None, "source"])
def test_list_skill_tags_only_counts_active_shared_listings(monkeypatch, mock_session, listing, tenant_id):
    session, query = mock_session
    _patch_session(monkeypatch, session)
    query.filter.return_value.group_by.return_value.order_by.return_value.all.return_value = [
        SimpleNamespace(tag="tools", count="2"),
        SimpleNamespace(tag=None, count=1),
    ]

    assert repo_db.list_skill_repository_tag_stats(tenant_id) == [{"tag": "tools", "count": 2}]
    deleted, tenant_scope, status = query.filter.call_args.args
    assert deleted.compare(listing.delete_flag != "Y")
    assert tenant_scope.compare(or_(tenant_id is None, listing.publisher_tenant_id == tenant_id))
    assert status.compare(listing.status == "shared")
