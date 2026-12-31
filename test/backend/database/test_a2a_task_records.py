# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from infrastructure.rdb import a2a_task_records, client
from infrastructure.rdb.base import SCHEMA
from infrastructure.rdb.a2a_task_records import A2AMessage, A2ATask


@pytest.fixture
def task_db(monkeypatch):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {SCHEMA: None}})
    A2ATask.metadata.create_all(engine, tables=[A2ATask.__table__, A2AMessage.__table__])

    @contextmanager
    def sessions():
        with Session(engine) as session, session.begin():
            yield session

    monkeypatch.setattr(client, "get_db_session", sessions)
    with sessions() as session:
        session.add(A2ATask(
            id="task", endpoint_id="endpoint", caller_tenant_id="tenant", caller_user_id="actor",
            context_id="context", task_state="TASK_STATE_WORKING",
        ))
    yield sessions
    engine.dispose()


@pytest.mark.parametrize("failed", [False, True])
def test_scoped_task_finalization_keeps_one_terminal_message(task_db, failed):
    get = a2a_task_records.load_task_view
    finish = a2a_task_records.store_task_result
    for foreign_scope in [("another-endpoint", "tenant", "actor"), ("endpoint", "other", "actor"),
                          ("endpoint", "tenant", "other")]:
        assert get("task", *foreign_scope) is None
        assert finish("task", *foreign_scope, "foreign", failed=False) is False

    assert finish("task", "endpoint", "tenant", "actor", "first", failed=failed)
    assert finish("task", "endpoint", "tenant", "actor", "retry", failed=not failed)
    view = get("task", "endpoint", "tenant", "actor")

    assert view["status"]["state"] == ("TASK_STATE_FAILED" if failed else "TASK_STATE_COMPLETED")
    assert view["contextId"] == "context"
    if not failed:
        assert view["artifacts"] == [{"artifactId": "answer", "parts": [{"text": "first"}]}]
    else:
        assert "artifacts" not in view
    with task_db() as session:
        message = session.query(A2AMessage).one()
        assert message.parts == [{"text": "Error: first" if failed else "first", "mediaType": "text/plain"}]


def test_legacy_standalone_reply_keeps_message_order(task_db):
    store = a2a_task_records.store_task_result
    assert store(None, "endpoint", "tenant", "actor", "answer", failed=False)
    assert store(None, "endpoint", "tenant", "actor", "busy", failed=True)
    with task_db() as session:
        records = session.query(A2AMessage).order_by(A2AMessage.message_index).all()
        assert [record.message_index for record in records] == [0, 1]
        assert all(record.task_id is None for record in records)
        assert records[-1].meta_data == {"endpoint_id": "endpoint", "error": True}


def test_streaming_admission_creates_queryable_task_without_client_context(task_db):
    task_id, context_id, has_task = a2a_task_records.record_inbound_message(
        "endpoint", "tenant", "actor", {"message": {"parts": [{"text": "Hello"}]}}, force_task=True,
    )

    assert has_task
    assert context_id.startswith("ctx_")
    view = a2a_task_records.load_task_view(task_id, "endpoint", "tenant", "actor")
    assert view["contextId"] == context_id
    assert view["status"]["state"] == "TASK_STATE_SUBMITTED"
