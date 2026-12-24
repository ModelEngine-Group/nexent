# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from sqlalchemy.dialects import postgresql

from management.db.system import runtime_recovery as repository


@pytest.fixture
def session(monkeypatch):
    current = Mock()
    current.execute.return_value.rowcount = 1

    @contextmanager
    def scope():
        yield current

    monkeypatch.setattr(repository, 'get_db_session', scope)
    return current


def statements(session):
    return [call.args[0].compile(dialect=postgresql.dialect()) for call in session.execute.call_args_list]


def test_no_automation_lock_owner_never_releases_any_task_lock(session):
    repository.fail_exact_owned_work(tenant_id='tenant', user_id='user', conversation_id=8,
                                     automation_run_id=31, automation_task_id=32)
    assert len(statements(session)) == 1


def test_unstarted_claim_compensation_checks_original_timestamp_and_actor(session):
    observed = datetime.now(timezone.utc)
    session.execute.return_value.first.return_value = (observed,)
    assert repository.claim_owned_evaluation_run(21, 'tenant', 'user') is observed
    assert repository.restore_unstarted_evaluation_run(21, 'tenant', 'user', observed)
    claim, restore = statements(session)
    assert 'RETURNING' in str(claim)
    assert restore.params['agent_evaluation_id_1'] == 21 and restore.params['updated_by_1'] == 'user'
    assert restore.params['update_time_1'] == observed
    assert restore.params['status_1'] == 'RUNNING'
    session.commit.assert_not_called()
