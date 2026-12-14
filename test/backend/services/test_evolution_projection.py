# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""A projection that follows the archive must wake up the same online analysis once."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID

import pytest
from redis.exceptions import RedisError
from sqlalchemy import text

from contracts.constants import environment
from contracts.conversation import MessageSource
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.trajectory import repository
from infrastructure.trace.trajectory_store import CaptureIdentity
from management.db.conversation import prepared_turn
from runtime import trajectory
from runtime.agentos import conversation_projection as projection
from test.backend.database import test_prepared_saved_user as turns

reply_db = turns.database


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "archive_first", "recover_after_commit", "disabled", "closed", "reopened", "wrong_run", "failed",
    "automation", "no_capture", "no_redis", "redis_error",
])
async def test_runtime_notifies_only_after_an_eligible_chat_finishes(reply_db, mocker, monkeypatch, case):
    with reply_db.sessions() as session:
        conversation = session.get(ConversationRecord, 42)
        conversation.online_evolution_enabled = case != "disabled"
        conversation.online_evolution_epoch = 1
    turn = prepared_turn.confirm_turn(turns.stage(turns.saved()))
    if case == "automation":
        turn = replace(turn, message_source=MessageSource.AUTOMATION)
    actor = ServicePrincipal(turn.user_id, turn.tenant_id)
    with reply_db.sessions() as session:
        conversation = session.get(ConversationRecord, 42)
        conversation.online_evolution_enabled = case != "closed"
        if case == "reopened":
            conversation.online_evolution_epoch = 3
        session.execute(text(
            "CREATE TABLE trajectory_execution_t (trajectory_id TEXT, conversation_id INTEGER, created_by TEXT, "
            "source_run_id TEXT, turn_no INTEGER, agent_id INTEGER, delete_flag TEXT)"
        ))
        session.execute(text(
            "INSERT INTO trajectory_execution_t VALUES (:trajectory, 42, 'actor', :run, :turn, 7, 'N')"
        ), [{"trajectory": UUID(int=i).hex, "run": "b" * 32 if case == "wrong_run" else turn.reference.run_id,
             "turn": i} for i in (1, 2)])
    monkeypatch.setattr(repository, "get_db_session", reply_db.sessions)
    monkeypatch.setattr(environment, "LOCAL_FILE_MONITORING_ENABLED", case != "no_capture")
    monkeypatch.setattr(environment, "REDIS_BACKEND_URL", None if case == "no_redis" else "redis://test")
    status = "failed" if case == "failed" else "completed"
    receipt = (turn.assistant_message_id, status)
    saved_receipt = receipt if case == "recover_after_commit" else None
    mocker.patch.object(projection, "get_prepared_projection_receipt", side_effect=[saved_receipt, receipt])
    result = SimpleNamespace(answer="answer", status=status, skill_files=[], checkpoints=[], projection=SimpleNamespace(
        units=[], search_records=[], image_urls=[], automation_proposals=[],
    ))
    mocker.patch.object(projection, "read_assistant_projection", return_value=result)
    persist = mocker.patch.object(projection, "persist_prepared_assistant_projection")
    mocker.patch.object(projection, "acknowledge_projection")
    mocker.patch.object(projection, "finalize_turn_metrics", return_value={"completed": True})

    async def inline(_name, function, *args, **kwargs):
        return function(*args, **kwargs)

    async def finish():
        assert await projection.finish_projection(turn, actor) == {"completed": True}

    def observe(*args):
        assert persist.call_count == (0 if saved_receipt else 1)
        assert prepared_turn.read_prepared_turn(turn.reference, turn.user_id, turn.tenant_id) is None
        if case == "redis_error":
            raise RedisError("offline")

    monkeypatch.setattr(projection, "_io", inline)
    publish = mocker.patch.object(trajectory, "publish", side_effect=observe)
    await finish()
    await finish()
    if case in {"archive_first", "recover_after_commit", "redis_error"}:
        publish.assert_called_once_with("redis://test", CaptureIdentity("tenant", "actor", "42", "7"), str(UUID(int=2)))
    else:
        publish.assert_not_called()
