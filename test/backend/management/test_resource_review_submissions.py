# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Submission immutability and publication orchestration without external I/O."""

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import JSON, Integer, MetaData, create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from contracts.errors.exceptions import ForbiddenError, McpNotFoundError, ReviewConflictError, UnauthorizedError
from contracts.system.review import ReviewDecisionRequest, ReviewListingActionRequest, ReviewListQuery
from management.db.agent.models import AgentRepository
from infrastructure.rdb.mcp_execution_records import McpMarketRecord
from infrastructure.rdb.skill_execution_records import SkillRepository
from management.db.repository.reviews import scope_conditions
from management.services.repository import reviews


def application(**updates):
    values = dict(
        review_id=11,
        tenant_id="tenant",
        resource_type="agent",
        source_resource_id=3,
        version_no=1,
        repository_id=None,
        submitted_user_id="submitter",
        submitted_at=datetime.now(timezone.utc),
        submit_description="note",
        resource_snapshot={
            "schema_version": 1,
            "payload": {"name": "frozen", "content": "note"},
        },
        review_status="pending_review",
        review_comment=None,
        reviewed_by=None,
        reviewed_at=None,
    )
    return SimpleNamespace(**{**values, **updates})


@pytest.mark.parametrize(
    "roles,resource_type,can_review,condition_count",
    [
        (("USER", "ADMIN"), "agent", True, 3),
        (("USER", "DEV"), "agent", False, 4),
        (("SU",), "mcp", True, 2),
        (("SU",), "agent", True, 3),
        ((), "mcp", False, 4),
    ],
)
def test_review_permissions_and_query_scope_use_all_membership_roles(
    roles, resource_type, can_review, condition_count
):
    assert reviews.can_decide(resource_type, roles) is can_review
    conditions = scope_conditions(resource_type, "actor", "tenant", roles)
    assert len(conditions) == condition_count
    sql = str(conditions[-1].compile(dialect=postgresql.dialect()))
    if condition_count == 4:
        assert "submitted_user_id" in sql
    elif condition_count == 3:
        assert "tenant_id" in sql


@pytest.fixture
def isolated(mocker):
    session = MagicMock()

    @contextmanager
    def transaction():
        yield session

    mocker.patch.object(reviews, "repository_unit_of_work", transaction)
    mocker.patch.object(reviews, "require_repository_access")
    mocker.patch.object(reviews, "lock_repository_source")
    mocker.patch.object(reviews, "_names", return_value={})
    mocker.patch.object(reviews, "create_repository_pending_review_notification")
    mocker.patch.object(reviews, "create_repository_review_notification")
    mocker.patch("management.services.notification.service.deactivate_notifications")
    return session


def test_same_pending_submission_returns_original_without_rewriting(isolated):
    record = application()
    isolated.scalar.return_value = record
    result = reviews.save_submission(
        "agent",
        3,
        "tenant",
        "submitter",
        "ADMIN",
        {"name": "frozen", "content": "note"},
        version_no=1,
    )
    assert result["review_id"] == "11"
    assert result["repository_id"] is None
    isolated.add.assert_not_called()
    reviews.create_repository_pending_review_notification.assert_not_called()


@pytest.mark.parametrize(
    "user,payload",
    [
        ("other", {"name": "frozen", "content": "note"}),
        ("submitter", {"name": "changed", "content": "note"}),
    ],
)
def test_pending_conflict_never_replaces_snapshot(isolated, user, payload):
    record = application()
    isolated.scalar.return_value = record
    with pytest.raises(ReviewConflictError, match="PENDING_REVIEW_EXISTS"):
        reviews.save_submission(
            "agent", 3, "tenant", user, "ADMIN", payload, version_no=1
        )
    assert record.resource_snapshot["payload"]["name"] == "frozen"
    isolated.add.assert_not_called()


def test_rejection_preserves_repository_and_records_final_opinion(isolated, mocker):
    record = application(repository_id=9)
    mocker.patch.object(reviews, "get_review", return_value=record)
    publish = mocker.patch.object(reviews, "_publish")
    result = reviews.decide_repository_review(
        11,
        "reviewer",
        "tenant",
        "ADMIN",
        ReviewDecisionRequest(decision="reject", reason="reason"),
    )
    publish.assert_not_called()
    assert result["status"] == "rejected"
    assert record.repository_id == 9
    assert record.review_comment == "reason"
    assert record.reviewed_by == "reviewer"


def test_approval_publishes_frozen_record_before_completing(isolated, mocker):
    record = application()
    mocker.patch.object(reviews, "get_review", return_value=record)

    def publish(session, pending, user):
        assert pending.review_status == "pending_review"
        assert pending.resource_snapshot["payload"]["name"] == "frozen"
        pending.repository_id = 27

    mocker.patch.object(reviews, "_publish", side_effect=publish)
    result = reviews.decide_repository_review(
        11, "reviewer", "tenant", "ADMIN", ReviewDecisionRequest(decision="approve")
    )
    assert result["repository_id"] == "27"
    assert result["status"] == "approved"


def test_publish_failure_does_not_complete_or_notify(isolated, mocker):
    record = application()
    mocker.patch.object(reviews, "get_review", return_value=record)
    mocker.patch.object(
        reviews, "_publish", side_effect=RuntimeError("publication failed")
    )
    with pytest.raises(RuntimeError, match="publication failed"):
        reviews.decide_repository_review(
            11, "reviewer", "tenant", "ADMIN", ReviewDecisionRequest(decision="approve")
        )
    assert record.review_status == "pending_review"
    assert record.reviewed_at is None
    reviews.create_repository_review_notification.assert_not_called()


def test_completed_review_cannot_be_overwritten(isolated, mocker):
    record = application(review_status="approved", review_comment="original")
    mocker.patch.object(reviews, "get_review", return_value=record)
    with pytest.raises(ReviewConflictError, match="REVIEW_ALREADY_PROCESSED"):
        reviews.decide_repository_review(
            11,
            "reviewer",
            "tenant",
            "ADMIN",
            ReviewDecisionRequest(decision="reject", reason="replacement"),
        )
    assert record.review_comment == "original"


def test_non_reviewer_cannot_decide_own_application(isolated, mocker):
    mocker.patch.object(reviews, "get_review", return_value=application())
    with pytest.raises(UnauthorizedError):
        reviews.decide_repository_review(
            11, "submitter", "tenant", "DEV", ReviewDecisionRequest(decision="approve")
        )


@pytest.mark.parametrize("kind", ["agent", "skill", "mcp"])
def test_withdraw_own_review_releases_source_without_publishing(isolated, mocker, kind):
    from management.services.notification.service import deactivate_notifications

    record = application(resource_type=kind, repository_id=9, delete_flag="N")
    get_review = mocker.patch.object(reviews, "get_review", return_value=record)
    publish = mocker.patch.object(reviews, "_publish")
    result = reviews.decide_repository_review(
        11, "submitter", "tenant", "DEV", SimpleNamespace(decision="withdraw")
    )
    assert result == {"review_id": "11", "withdrawn": True}
    reviews.lock_repository_source.assert_called_once_with(isolated, kind, "tenant", 3)
    assert get_review.call_args.kwargs == {"for_update": True}
    assert record.delete_flag == "Y" and record.updated_by == "submitter"
    assert record.repository_id == 9 and record.reviewed_at is None
    publish.assert_not_called()
    isolated.execute.assert_not_called()
    reviews.create_repository_review_notification.assert_not_called()
    deactivate_notifications.assert_called_once_with(
        event_type="repository_review_pending", resource_type="resource_review",
        unique_id=11, updated_by="submitter",
    )


@pytest.mark.parametrize("actor,tenant", [("reviewer", "tenant"), ("submitter", "other")])
def test_even_global_mcp_reviewers_cannot_withdraw_for_others(isolated, mocker, actor, tenant):
    record = application(resource_type="mcp", delete_flag="N")
    mocker.patch.object(reviews, "get_review", return_value=record)
    with pytest.raises(UnauthorizedError):
        reviews.decide_repository_review(11, actor, tenant, "SU", SimpleNamespace(decision="withdraw"))
    assert record.delete_flag == "N"
    isolated.flush.assert_not_called()


@pytest.mark.parametrize("status", ["approved", "rejected", None])
def test_withdrawal_rechecks_locked_application(isolated, mocker, status):
    locked = application(review_status=status) if status else None
    mocker.patch.object(reviews, "get_review", side_effect=[application(), locked])
    with pytest.raises(ReviewConflictError, match="REVIEW_ALREADY_PROCESSED"):
        reviews.decide_repository_review(11, "submitter", "tenant", "DEV", SimpleNamespace(decision="withdraw"))
    isolated.flush.assert_not_called()


def test_approval_loses_race_to_withdrawal(isolated, mocker):
    mocker.patch.object(reviews, "get_review", side_effect=[application(), None])
    publish = mocker.patch.object(reviews, "_publish")
    with pytest.raises(ReviewConflictError, match="REVIEW_ALREADY_PROCESSED"):
        reviews.decide_repository_review(11, "reviewer", "tenant", "ADMIN", ReviewDecisionRequest(decision="approve"))
    publish.assert_not_called()


@pytest.mark.parametrize(
    "kind,operation,id_key,status_key",
    [
        ("agent", "repository.agent.publishing.update_agent_repository_status_impl", "agent_repository_id", "status"),
        ("skill", "skill.repository.update_skill_repository_status_impl", "skill_repository_id", "status"),
        ("mcp", "repository.mcp.service.change_mcp_market_status_impl", "market_id", "new_status"),
    ],
)
def test_take_down_uses_live_listing_and_keeps_approval(isolated, mocker, kind, operation, id_key, status_key):
    record = application(resource_type=kind, review_status="approved", repository_id=9,
                         reviewed_at=datetime.now(timezone.utc), reviewed_by="reviewer")
    original = vars(record).copy()
    mocker.patch.object(reviews, "get_review", return_value=record)
    owners = mocker.patch.object(reviews, "current_listing_owners", return_value={11: "owner"})
    change = mocker.patch("management.services." + operation)
    result = reviews.decide_repository_review(
        11, "owner", "tenant", "DEV", SimpleNamespace(decision="take_down")
    )
    assert result == {"review_id": "11", "taken_down": True}
    reviews.lock_repository_source.assert_called_once_with(isolated, kind, "tenant", 3)
    owners.assert_called_once_with(isolated, [record], for_update=True)
    change.assert_called_once_with(**{id_key: 9, status_key: "not_shared", "user_id": "owner", "tenant_id": "tenant"})
    assert vars(record) == original
    reviews.create_repository_review_notification.assert_not_called()


@pytest.mark.parametrize(
    "status,owners,error",
    [
        ("pending_review", {11: "submitter"}, ReviewConflictError),
        ("rejected", {11: "submitter"}, ReviewConflictError),
        ("approved", {}, ReviewConflictError),
        ("approved", {11: "other"}, UnauthorizedError),
    ],
)
def test_take_down_rechecks_current_approval_under_lock(isolated, mocker, status, owners, error):
    original = application(review_status="approved", repository_id=9)
    locked = application(review_status=status, repository_id=9)
    mocker.patch.object(reviews, "get_review", side_effect=[original, locked])
    mocker.patch.object(reviews, "current_listing_owners", return_value=owners)
    change = mocker.patch("management.services.repository.agent.publishing.update_agent_repository_status_impl")
    with pytest.raises(error):
        reviews.decide_repository_review(11, "submitter", "tenant", "DEV", SimpleNamespace(decision="take_down"))
    change.assert_not_called()
    isolated.flush.assert_not_called()


@pytest.mark.parametrize(
    "failure,expected,message",
    [
        (ForbiddenError, UnauthorizedError, "Repository take-down permission is required"),
        (McpNotFoundError, ReviewConflictError, "REVIEW_MAPPING_CONFLICT"),
        (ValueError, ReviewConflictError, "REVIEW_MAPPING_CONFLICT"),
    ],
)
def test_failed_mcp_take_down_preserves_approval(isolated, mocker, failure, expected, message):
    record = application(resource_type="mcp", review_status="approved", repository_id=9, reviewed_by="reviewer")
    original = vars(record).copy()
    mocker.patch.object(reviews, "get_review", return_value=record)
    mocker.patch.object(reviews, "current_listing_owners", return_value={record.review_id: "owner"})
    cause = failure("Listing changed")
    change = mocker.patch("management.services.repository.mcp.service.change_mcp_market_status_impl", side_effect=cause)

    with pytest.raises(expected, match=message) as exc:
        reviews.decide_repository_review(
            record.review_id, "owner", "tenant", "DEV", ReviewListingActionRequest(decision="take_down")
        )

    assert exc.value.__cause__ is cause
    change.assert_called_once_with(market_id=9, new_status="not_shared", user_id="owner", tenant_id="tenant")
    assert vars(record) == original
    isolated.flush.assert_not_called()
    reviews.create_repository_review_notification.assert_not_called()


@pytest.mark.parametrize("kind", ["agent", "skill", "mcp"])
def test_withdrawn_request_disappears_and_resubmission_gets_new_id(isolated, mocker, kind):
    # Translate PostgreSQL storage types only on the isolated SQLite table.
    model = reviews.ResourceReview
    table = model.__table__.to_metadata(MetaData(), schema=None)
    table.c.review_id.type = Integer()
    table.c.resource_snapshot.type = JSON()
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {model.__table__.schema: None}})
    table.create(engine)
    with Session(engine) as session:
        mocker.patch.object(reviews, "repository_unit_of_work", return_value=nullcontext(session))
        args = (kind, 3, "tenant", "submitter", "DEV", {"name": "Example"}, 1 if kind == "agent" else None)
        first = reviews.save_submission(*args)
        assert first["allowed_actions"] == ["withdraw"]
        review_id = int(first["review_id"])
        identity = ("submitter", "tenant", "DEV")
        request = SimpleNamespace(decision="withdraw")
        reviews.decide_repository_review(review_id, *identity, request)
        assert reviews.list_reviews(session, *identity, ReviewListQuery()) == ([], 0)
        with pytest.raises(LookupError):
            reviews.decide_repository_review(review_id, *identity, request)
        second = reviews.save_submission(*args)
        assert second["review_id"] != first["review_id"]
        rows, total = reviews.list_reviews(session, *identity, ReviewListQuery())
        assert total == 1 and str(rows[0].review_id) == second["review_id"]
    engine.dispose()


def test_decision_cannot_resolve_record_outside_caller_tenant(isolated, mocker):
    get_review = mocker.patch.object(reviews, "get_review", return_value=None)
    with pytest.raises(LookupError):
        reviews.decide_repository_review(
            11, "other_admin", "tenant-1", "ADMIN", ReviewDecisionRequest(decision="approve")
        )
    get_review.assert_called_once_with(
        isolated, 11, "other_admin", "tenant-1", "ADMIN"
    )


def test_authorized_scope_preserves_existing_role_boundaries():
    compile_sql = lambda conditions: str(
        conditions[-1].compile(dialect=postgresql.dialect())
    )
    assert "submitted_user_id" in compile_sql(
        scope_conditions("agent", "u", "t", "DEV")
    )
    assert len(scope_conditions("agent", "u", "t", "ADMIN")) == 3
    assert len(scope_conditions("mcp", "u", "t", "SU")) == 2
    assert (
        ReviewListQuery(resource_type="agent", status="approved").resource_type
        == "agent"
    )


@pytest.mark.parametrize("model", [AgentRepository, SkillRepository, McpMarketRecord])
def test_repository_tables_have_no_added_review_columns(model):
    assert not (
        {
            "submitted_at",
            "submitted_user_id",
            "submit_description",
            "review_comment",
            "submission_revision",
            "published_at",
        }
        & set(model.__table__.columns.keys())
    )


def test_latest_review_summary_is_batched_and_does_not_replace_repository_state(
    isolated, mocker
):
    from contextlib import nullcontext

    record = application()
    isolated.scalars.return_value.all.return_value = [record]
    mocker.patch.object(reviews, "get_db_session", return_value=nullcontext(isolated))
    mocker.patch(
        "infrastructure.rdb.membership.get_user_tenant_by_user_id",
        return_value={"user_role": "DEV"},
    )
    items = [
        {"agent_id": 3, "repository_info": [{"status": "shared"}]},
        {"agent_id": 4},
    ]
    reviews.attach_latest_reviews(items, "agent", "agent_id", "submitter", "tenant")
    isolated.scalars.assert_called_once()
    assert items[0]["latest_review"]["review_id"] == "11"
    assert items[0]["latest_review"]["status"] == "pending_review"
    assert items[0]["repository_info"] == [{"status": "shared"}]
    assert items[1]["latest_review"] is None


def test_invalid_publication_field_is_rejected_before_creating_pending_application(
    isolated,
):
    with pytest.raises(ValueError, match="name exceeds"):
        reviews.save_submission(
            "agent",
            3,
            "tenant",
            "submitter",
            "ADMIN",
            {"name": "x" * 101},
            version_no=1,
        )
    isolated.add.assert_not_called()
