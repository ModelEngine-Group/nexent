# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import pytest

from management.services.notification import service as notifications
from management.services.repository import reviews

from management.services.repository.agent import publishing as svc
from management.services.repository.agent import common as shared

CASE_ID = 'UT-BE-AUTO-2448EA6E8C27143B'

TENANT_ID = 'tenant-a'
USER_ID = 'su-user-1'
AGENT_REPOSITORY_ID = 9001
AGENT_ID = 7001
PUBLISHER_USER_ID = 'publisher-user-1'
EVENT_TYPE_PENDING = 'repository_review_pending'

_MOCK_NAMES = (
    'get_agent_repository_by_id',
    'update_agent_repository_status_by_id',
    'reset_agent_repository_status',
    '_get_user_role',
    'create_repository_review_notification',
    'deactivate_notifications',
)


def _make_record(status):
    return {
        'agent_repository_id': AGENT_REPOSITORY_ID,
        'agent_id': AGENT_ID,
        'author': 'author-a',
        'submitted_by': 'submitter@example.com',
        'name': 'agent-a',
        'display_name': 'Agent A',
        'description': 'desc',
        'status': status,
        'tags': ['tag-a'],
        'tool_count': 2,
        'version_name': 'V1',
        'icon': 'icon',
        'downloads': 0,
        'content': '',
        'publisher_tenant_id': TENANT_ID,
        'publisher_user_id': PUBLISHER_USER_ID,
    }


def _install_mocks(monkeypatch):
    mocks = {}
    for name in _MOCK_NAMES:
        patched = mock.Mock()
        owner = shared if name == 'reset_agent_repository_status' else svc
        monkeypatch.setattr(owner, name, patched)
        mocks[name] = patched
    mocks['update_agent_repository_status_by_id'].return_value = 1
    mocks['_get_user_role'].return_value = 'SU'
    return mocks


def _call_impl(mocks, current, new, content=None, notify_content=None):
    record = _make_record(current)
    updated = _make_record(new)
    mocks['get_agent_repository_by_id'].side_effect = [record, updated]
    return svc.update_agent_repository_status_impl(
        agent_repository_id=AGENT_REPOSITORY_ID,
        status=new,
        user_id=USER_ID,
        tenant_id=TENANT_ID,
        notify_content=notify_content,
        content=content,
    )


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage('D1')
def test_su_agent_repository_status_transitions(monkeypatch, caplog):
    for status, decision, reason in (("rejected", "rejected", "reason-rejected"), ("shared", "approved", None)):
        mocks = _install_mocks(monkeypatch)
        session = mock.MagicMock()
        record = SimpleNamespace(
            review_id=71, repository_id=AGENT_REPOSITORY_ID, source_resource_id=AGENT_ID,
            resource_type="agent", version_no=1, review_status="pending_review", tenant_id=TENANT_ID,
            submitted_user_id=PUBLISHER_USER_ID, resource_snapshot={"payload": _make_record("pending_review")},
            submitted_at=datetime.now(timezone.utc), submit_description="submission",
        )
        target = SimpleNamespace(agent_repository_id=AGENT_REPOSITORY_ID, status="not_shared")
        session.scalars.return_value.all.return_value = [record]
        session.scalar.side_effect = [object(), target]
        monkeypatch.setattr(reviews, "repository_unit_of_work", lambda session=session: nullcontext(session))
        monkeypatch.setattr(reviews, "get_review", mock.Mock(return_value=record))
        monkeypatch.setattr(reviews, "lock_repository_source", mock.Mock())
        monkeypatch.setattr(reviews, "require_repository_access", mock.Mock())
        monkeypatch.setattr(reviews, "can_decide", mock.Mock(return_value=True))
        monkeypatch.setattr(reviews, "_names", mock.Mock(return_value={}))
        notify = mock.Mock()
        deactivate = mock.Mock()
        monkeypatch.setattr(reviews, "create_repository_review_notification", notify)
        monkeypatch.setattr(notifications, "deactivate_notifications", deactivate)

        result = _call_impl(mocks, "pending_review", status, content=reason)
        assert result["status"] == decision and result["repository_id"] == str(AGENT_REPOSITORY_ID)
        assert result["review_comment"] == reason and result["reviewed_by"] == USER_ID
        assert target.status == ("shared" if decision == "approved" else "not_shared")
        if decision == "approved":
            session.execute.assert_called_once()
            assert "not_shared" in session.execute.call_args.args[0].compile().params.values()
        else:
            session.execute.assert_not_called()
        mocks["_get_user_role"].assert_called_once_with(USER_ID)
        mocks["update_agent_repository_status_by_id"].assert_not_called()
        notify.assert_called_once_with(
            resource_type="resource_review", review_status=status, receiver_user_id=PUBLISHER_USER_ID,
            tenant_id=TENANT_ID, unique_id=71, created_by=USER_ID,
            details={"review_id": "71", "resource_type": "agent", "repository_id": str(AGENT_REPOSITORY_ID),
                     "name": "Agent A", "content": reason or ""},
        )
        deactivate.assert_called_once_with(
            event_type=EVENT_TYPE_PENDING, resource_type="resource_review", unique_id=71, updated_by=USER_ID,
        )

    mocks = _install_mocks(monkeypatch)
    result = _call_impl(mocks, 'shared', 'not_shared')
    assert result['status'] == 'not_shared'
    mocks['reset_agent_repository_status'].assert_called_once_with(
        agent_repository_id=AGENT_REPOSITORY_ID,
        agent_id=AGENT_ID,
        status='not_shared',
        publisher_tenant_id=TENANT_ID,
    )
    mocks['create_repository_review_notification'].assert_not_called()
    mocks['deactivate_notifications'].assert_not_called()

    illegal_transitions = [
        ('pending_review', 'not_shared'),
        ('rejected', 'shared'),
        ('not_shared', 'pending_review'),
        ('rejected', 'not_shared'),
    ]
    for current, new in illegal_transitions:
        mocks = _install_mocks(monkeypatch)
        mocks['get_agent_repository_by_id'].return_value = _make_record(current)
        with pytest.raises(ValueError, match='Invalid status transition'):
            svc.update_agent_repository_status_impl(
                agent_repository_id=AGENT_REPOSITORY_ID,
                status=new,
                user_id=USER_ID,
                tenant_id=TENANT_ID,
            )
        mocks['update_agent_repository_status_by_id'].assert_not_called()
        mocks['reset_agent_repository_status'].assert_not_called()
        mocks['create_repository_review_notification'].assert_not_called()
        mocks['deactivate_notifications'].assert_not_called()

    mocks = _install_mocks(monkeypatch)
    with pytest.raises(ValueError) as exc_info:
        svc.update_agent_repository_status_impl(
            agent_repository_id=AGENT_REPOSITORY_ID,
            status='archived',
            user_id=USER_ID,
            tenant_id=TENANT_ID,
        )
    assert 'Invalid status' in str(exc_info.value)
    assert 'archived' in str(exc_info.value)
    mocks['get_agent_repository_by_id'].assert_not_called()
    mocks['update_agent_repository_status_by_id'].assert_not_called()
    mocks['reset_agent_repository_status'].assert_not_called()

    mocks = _install_mocks(monkeypatch)
    mocks['get_agent_repository_by_id'].return_value = None
    with pytest.raises(ValueError, match='Repository listing not found'):
        svc.update_agent_repository_status_impl(
            agent_repository_id=AGENT_REPOSITORY_ID,
            status='shared',
            user_id=USER_ID,
            tenant_id=TENANT_ID,
        )
    mocks['update_agent_repository_status_by_id'].assert_not_called()
    mocks['reset_agent_repository_status'].assert_not_called()

    mocks = _install_mocks(monkeypatch)
    mocks['get_agent_repository_by_id'].return_value = _make_record('shared')
    mocks['update_agent_repository_status_by_id'].return_value = 0
    with pytest.raises(ValueError, match='Repository listing not found'):
        svc.update_agent_repository_status_impl(
            agent_repository_id=AGENT_REPOSITORY_ID,
            status='not_shared',
            user_id=USER_ID,
            tenant_id=TENANT_ID,
        )
    mocks['update_agent_repository_status_by_id'].assert_called_once()
    mocks['reset_agent_repository_status'].assert_not_called()
    mocks['create_repository_review_notification'].assert_not_called()
    mocks['deactivate_notifications'].assert_not_called()

    secret_markers = ('api_key', 'apikey', 'token', 'password', 'secret')
    for rec in caplog.records:
        message = rec.getMessage().lower()
        assert not any(marker in message for marker in secret_markers)
