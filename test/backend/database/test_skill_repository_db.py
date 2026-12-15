# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Focused unit tests for skill repository database helpers."""

from test.common.contract_stubs import install_shared_contract_stub
import sys
from datetime import datetime
from unittest.mock import MagicMock

import pytest
from sqlalchemy import column, table


agent_repository_consts = MagicMock()
agent_repository_consts.STATUS_NOT_SHARED = "not_shared"
agent_repository_consts.STATUS_PENDING_REVIEW = "pending_review"
install_shared_contract_stub(agent_repository_consts, 'agent_repository')

client_mock = MagicMock()
client_mock.get_db_session = MagicMock()
client_mock.as_dict = MagicMock(side_effect=lambda record: record.payload)
client_mock.filter_property = MagicMock(side_effect=lambda payload, _model: payload)
sys.modules["infrastructure.rdb.client"] = client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])


class _SkillRepositoryModel:
    skill_repository_id = MagicMock(name="skill_repository_id")
    publisher_tenant_id = MagicMock(name="publisher_tenant_id")
    publisher_user_id = MagicMock(name="publisher_user_id")
    skill_id = MagicMock(name="skill_id")
    name = MagicMock(name="name")
    description = MagicMock(name="description")
    source = MagicMock(name="source")
    submitted_by = MagicMock(name="submitted_by")
    submitted_user_id = MagicMock(name="submitted_user_id")
    submitted_at = MagicMock(name="submitted_at")
    submit_description = MagicMock(name="submit_description")
    review_comment = MagicMock(name="review_comment")
    submission_revision = MagicMock(name="submission_revision")
    published_at = MagicMock(name="published_at")
    category_id = MagicMock(name="category_id")
    tags = MagicMock(name="tags")
    icon = MagicMock(name="icon")
    downloads = MagicMock(name="downloads")
    status = MagicMock(name="status")
    content = MagicMock(name="content")
    delete_flag = MagicMock(name="delete_flag")
    create_time = MagicMock(name="create_time")
    update_time = MagicMock(name="update_time")

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)
        self.skill_repository_id = kwargs.get("skill_repository_id", 1)


db_models_mock = MagicMock()
db_models_mock.SkillRepository = _SkillRepositoryModel
sys.modules["management.db.models"] = db_models_mock

from management.db.skill import catalog as repo_db


def _session_context(session):
    context = MagicMock()
    context.__enter__.return_value = session
    context.__exit__.return_value = None
    return context


def _patch_session(monkeypatch, session):
    monkeypatch.setattr(repo_db, "get_db_session", lambda db_session=None: _session_context(db_session or session))


def _patch_update(monkeypatch):
    statement = MagicMock()
    statement.where.return_value = statement
    statement.values.return_value = statement
    monkeypatch.setattr(repo_db, "update", lambda _model: statement)
    return statement


@pytest.fixture
def mock_session():
    session = MagicMock()
    query = MagicMock()
    session.query.return_value = query
    return session, query


@pytest.fixture
def listing_table(monkeypatch):
    columns = (
        "skill_repository_id",
        "skill_id",
        "publisher_tenant_id",
        "status",
        "delete_flag",
        "skill_zip_base64",
        "skill_info_json",
        "update_time",
        "updated_by",
    )
    listing = table("ag_skill_repository_t", *(column(name) for name in columns))
    monkeypatch.setattr(repo_db, "SkillRepository", listing.c)
    monkeypatch.setattr(repo_db, "update", lambda _: listing.update())


def test_insert_repository_record_applies_defaults(monkeypatch, mock_session):
    session, _ = mock_session
    _patch_session(monkeypatch, session)

    repository_id = repo_db.insert_skill_repository_record(
        {"skill_id": 8, "name": "Skill A", "status": None},
        "tenant-1",
        "user-1",
    )

    assert repository_id == 1
    inserted = session.add.call_args.args[0]
    assert inserted.status == "not_shared"
    assert inserted.publisher_tenant_id == "tenant-1"
    assert inserted.created_by == "user-1"
    session.flush.assert_called_once()


def test_get_repository_by_id_and_publisher(monkeypatch, mock_session):
    session, query = mock_session
    record = MagicMock(payload={"skill_repository_id": 3})
    query.filter.return_value.first.return_value = record
    _patch_session(monkeypatch, session)

    assert repo_db.get_skill_repository_by_id_and_publisher(3, "tenant-1") == {
        "skill_repository_id": 3
    }


def test_get_repository_by_skill_id_with_optional_tenant(monkeypatch, mock_session):
    session, query = mock_session
    record = MagicMock(payload={"skill_id": 8})
    query.filter.return_value = query
    query.order_by.return_value = query
    query.first.return_value = record
    _patch_session(monkeypatch, session)

    assert repo_db.get_skill_repository_by_skill_id(
        8,
        publisher_tenant_id="tenant-1",
        statuses={"pending_review", "rejected"},
    ) == {"skill_id": 8}
    assert query.filter.call_count == 3
    query.order_by.assert_called_once_with(
        repo_db.SkillRepository.update_time.desc().nulls_last(), repo_db.SkillRepository.skill_repository_id.desc()
    )


def test_get_repository_by_skill_id_without_status_filter(monkeypatch, mock_session):
    session, query = mock_session
    query.filter.return_value = query
    query.order_by.return_value = query
    query.first.return_value = None
    _patch_session(monkeypatch, session)

    assert repo_db.get_skill_repository_by_skill_id(8) is None
    assert query.filter.call_count == 1


@pytest.mark.parametrize(("delete_flag", "source_active"), [("N", True), ("Y", False), (None, False)])
def test_lock_repository_source_checks_deleted_and_missing_skills(
    monkeypatch, mock_session, delete_flag, source_active
):
    session, _ = mock_session
    source = table("ag_skill_info_t", column("skill_id"), column("delete_flag"))
    monkeypatch.setattr(repo_db, "SkillInfo", source.c)
    session.scalar.return_value = delete_flag

    assert repo_db.lock_skill_repository_source(8, db_session=session) is source_active

    session.scalar.assert_called_once()
    query = session.scalar.call_args.args[0].compile()
    assert dict(query.params) == {"skill_id_1": 8}
    assert "SELECT ag_skill_info_t.delete_flag" in str(query)
    assert "WHERE ag_skill_info_t.skill_id = :skill_id_1 FOR UPDATE" in str(query)


def test_reset_repository_status_resets_matching_peer_records(monkeypatch, mock_session):
    session, _ = mock_session
    session.execute.return_value.rowcount = 2
    _patch_session(monkeypatch, session)
    statement = _patch_update(monkeypatch)

    affected = repo_db.reset_skill_repository_status(
        repository_id=5,
        skill_id=8,
        status="pending_review",
        publisher_tenant_id="tenant-1",
    )

    assert affected == 2
    assert statement.values.call_args.kwargs == {"status": "not_shared"}


@pytest.mark.usefixtures("listing_table")
@pytest.mark.parametrize(
    ("include_pending_review", "keep_repository_id", "actor", "expected_actor", "statuses"),
    [
        (False, 5, "user-1", "user-1", ["not_shared"]),
        (True, None, None, "system", ["not_shared", "pending_review"]),
    ],
)
def test_retire_inactive_snapshots_updates_only_audit_fields(
    mock_session, include_pending_review, keep_repository_id, actor, expected_actor, statuses
):
    session, _ = mock_session
    repo_db.retire_inactive_skill_listings(
        8,
        "tenant-1",
        user_id=actor,
        db_session=session,
        keep_repository_id=keep_repository_id,
        include_pending_review=include_pending_review,
    )

    session.execute.assert_called_once()
    query = session.execute.call_args.args[0].compile()
    updates, where = str(query).split(" WHERE ", 1)
    assert updates.split(" SET ", 1)[1] == "delete_flag=:delete_flag, update_time=now(), updated_by=:updated_by"
    assert "ag_skill_repository_t.status IN" in where
    assert "ag_skill_repository_t.delete_flag != :delete_flag_1" in where
    assert "ag_skill_repository_t.skill_id = :skill_id_1" in where
    assert "ag_skill_repository_t.publisher_tenant_id = :publisher_tenant_id_1" in where
    assert ("ag_skill_repository_t.skill_repository_id !=" in where) is (keep_repository_id is not None)
    assert query.params == {
        "delete_flag": "Y",
        "updated_by": expected_actor,
        "skill_id_1": 8,
        "publisher_tenant_id_1": "tenant-1",
        "status_1": statuses,
        "delete_flag_1": "Y",
        **({"skill_repository_id_1": keep_repository_id} if keep_repository_id is not None else {}),
    }


def test_list_repository_summaries_with_filters(monkeypatch, mock_session):
    session, query = mock_session
    created_at = datetime(2026, 1, 2, 3, 4, 5)
    updated_at = datetime(2026, 2, 3, 4, 5, 6)
    row = MagicMock(
        skill_repository_id=1,
        skill_id=8,
        submitted_by="dev@example.com",
        name="Skill A",
        description="description",
        source="custom",
        status="shared",
        category_id=2,
        tags=["tag"],
        icon="skill",
        downloads=4,
        content="please review",
        create_time=created_at,
        update_time=updated_at,
    )
    query.filter.return_value = query
    query.count.return_value = 1
    query.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [
        row
    ]
    _patch_session(monkeypatch, session)
    monkeypatch.setattr(repo_db, "or_", MagicMock())
    monkeypatch.setattr(repo_db.func, "array_to_string", MagicMock())

    result = repo_db.list_skill_repository_summaries(
        "tenant-1",
        status="shared",
        skill_id=8,
        category_id=2,
        page=2,
        page_size=5,
        search="tag",
        sort_by_update_time=True,
    )

    assert result["items"][0]["created_at"] == created_at.isoformat()
    assert result["items"][0]["update_time"] == updated_at.isoformat()
    assert result["items"][0]["content"] == "please review"
    assert result["pagination"] == {
        "page": 2,
        "page_size": 5,
        "total": 1,
        "total_pages": 1,
    }


def test_apply_repository_filters_skips_tenant_filter_for_cross_tenant_listing():
    query = MagicMock()
    query.filter.return_value = query

    repo_db._apply_skill_repository_filters(
        query,
        publisher_tenant_id=None,
        status="pending_review",
        skill_id=None,
        category_id=None,
        skill_ids=None,
        search=None,
        tag=None,
    )

    query.filter.assert_any_call(repo_db.SkillRepository.delete_flag != "Y")
    assert all(
        "publisher_tenant_id" not in str(argument)
        for call in query.filter.call_args_list
        for argument in call.args
    )


def test_update_repository_returns_zero_without_allowed_fields():
    assert repo_db.update_skill_repository_by_id(
        repository_id=1,
        publisher_tenant_id="tenant-1",
        user_id="user-1",
        updates={"unknown": "value"},
    ) == 0


@pytest.mark.parametrize("publisher_user_id", [None, "publisher-2"])
def test_update_repository_executes_allowed_fields(monkeypatch, mock_session, publisher_user_id):
    session, _ = mock_session
    session.execute.return_value.rowcount = 1
    _patch_session(monkeypatch, session)
    statement = _patch_update(monkeypatch)

    affected = repo_db.update_skill_repository_by_id(
        repository_id=1,
        publisher_tenant_id="tenant-1",
        user_id="user-1",
        updates={"name": "Updated", "unknown": "ignored"},
        publisher_user_id=publisher_user_id,
    )

    assert affected == 1
    values = statement.values.call_args.kwargs
    assert values == {
        "name": "Updated",
        "updated_by": "user-1",
        **({"publisher_user_id": publisher_user_id} if publisher_user_id is not None else {}),
    }


def test_update_repository_status_applies_optional_values(monkeypatch, mock_session):
    session, _ = mock_session
    session.execute.return_value.rowcount = 1
    _patch_session(monkeypatch, session)
    statement = _patch_update(monkeypatch)

    affected = repo_db.update_skill_repository_status_by_id(
        repository_id=1,
        status="pending_review",
        user_id="user-1",
        filter_publisher_tenant_id="tenant-1",
        publisher_tenant_id="tenant-2",
        publisher_user_id="user-2",
        submitted_by="dev@example.com",
        content="please review",
    )

    assert affected == 1
    values = statement.values.call_args.kwargs
    assert values["publisher_tenant_id"] == "tenant-2"
    assert values["content"] == "please review"


@pytest.mark.usefixtures("listing_table")
@pytest.mark.parametrize("matched_rows", [0, 1])
def test_update_repository_status_compares_expected_status(monkeypatch, mock_session, matched_rows):
    session, _ = mock_session
    session.execute.return_value.rowcount = matched_rows
    get_session = MagicMock(return_value=_session_context(session))
    monkeypatch.setattr(repo_db, "get_db_session", get_session)

    affected = repo_db.update_skill_repository_status_by_id(
        repository_id=8,
        status="shared",
        user_id="reviewer",
        filter_publisher_tenant_id="tenant-1",
        expected_status="pending_review",
        db_session=session,
    )

    assert affected == matched_rows
    get_session.assert_called_once_with(session)
    session.execute.assert_called_once()
    query = session.execute.call_args.args[0].compile()
    where = str(query).split(" WHERE ", 1)[1]
    assert "ag_skill_repository_t.status = :status_1" in where
    assert query.params == {
        "status": "shared",
        "updated_by": "reviewer",
        "skill_repository_id_1": 8,
        "delete_flag_1": "Y",
        "publisher_tenant_id_1": "tenant-1",
        "status_1": "pending_review",
    }


def test_increment_downloads_updates_audit_user(monkeypatch, mock_session):
    session, _ = mock_session
    session.execute.return_value.rowcount = 1
    _patch_session(monkeypatch, session)
    statement = _patch_update(monkeypatch)
    monkeypatch.setattr(repo_db.func, "coalesce", MagicMock(return_value=0))

    affected = repo_db.increment_skill_repository_downloads(
        repository_id=1,
        user_id="user-1",
        increment=2,
    )

    assert affected == 1
    assert statement.values.call_args.kwargs["updated_by"] == "user-1"


def test_list_repository_by_skill_ids_handles_empty_input():
    assert repo_db.list_skill_repository_by_skill_ids(
        [],
        statuses={"shared"},
        publisher_tenant_id="tenant-1",
    ) == []


def test_list_repository_by_skill_ids_maps_rows(monkeypatch, mock_session):
    session, query = mock_session
    created_at = datetime(2026, 1, 1)
    row = MagicMock(
        skill_repository_id=1,
        skill_id=8,
        status="shared",
        downloads=3,
        create_time=created_at,
    )
    query.filter.return_value.order_by.return_value.all.return_value = [row]
    _patch_session(monkeypatch, session)

    assert repo_db.list_skill_repository_by_skill_ids(
        [8],
        statuses={"shared"},
        publisher_tenant_id="tenant-1",
    ) == [{
        "skill_repository_id": 1,
        "skill_id": 8,
        "status": "shared",
        "content": row.content,
        "downloads": 3,
        "create_time": created_at,
    }]
