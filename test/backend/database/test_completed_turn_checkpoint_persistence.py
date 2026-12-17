# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""WT-003/004: project, save and reload whole-turn checkpoints atomically."""

import json
from contextlib import nullcontext

import pytest
from agentos.protocol import PreparedAgentRun
from infrastructure.rdb import conversation_projection as projection_store
from infrastructure.rdb import conversation_turn_metrics as metrics_store
from management.db.conversation import repository
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt
from management.services.agent.preparation.evaluation_snapshot import _prepare_conversation_history
from infrastructure.agent_output.prepared_projection import _collect_checkpoint
from sqlalchemy import MetaData, select

from infrastructure.rdb.conversation_record import ConversationMessage, ConversationMessageUnit
from test.backend.database.test_prepared_saved_user import database as database
from test.backend.database.test_prepared_turn_resume import receipt_table as receipt_table


def proposal(**changes):
    return {"coverage_scope": "current_completed_turn", "summary": {"markdown": "WHOLE_TURN"},
            "history_tail_message_id": 61, "previous_summary_unit_id": 1,
            "trigger": "completed_turn", **changes}


@pytest.fixture
def history_db(database, receipt_table, mocker):
    with database.sessions() as session:
        metadata = MetaData()
        ConversationMessageUnit.__table__.to_metadata(metadata, schema=None)
        metadata.create_all(session.get_bind())
        session.get(ConversationMessage, 23).minio_files = None
        session.add_all([
            ConversationMessage(message_id=61, conversation_id=42, message_index=1,
                message_role="assistant", message_content="HISTORY_RAW" * 10000, status="completed",
                created_by="actor", updated_by="actor", delete_flag="N"),
            ConversationMessage(message_id=62, conversation_id=42, message_index=2,
                message_role="user", message_content="CURRENT_TASK", status="completed",
                created_by="actor", updated_by="actor", delete_flag="N"),
            ConversationMessage(message_id=63, conversation_id=42, message_index=3,
                message_role="assistant", message_content="", status="streaming", streaming_owner="management",
                created_by="actor", updated_by="actor", delete_flag="N"),
            ConversationMessageUnit(unit_id=1, message_id=61, conversation_id=42, unit_index=0,
                unit_type="history_summary", unit_status="completed", delete_flag="N", created_by="actor",
                unit_content=json.dumps({"summary": {"markdown": "OLD_SUMMARY"}, "covered_through_message_id": 61})),
        ])
    mocker.patch.object(projection_store, "get_db_session",
        side_effect=lambda session=None: nullcontext(session) if session is not None else database.sessions())
    mocker.patch.object(repository, "_get_user_tenant", return_value={"tenant_id": "tenant"})
    mocker.patch.object(repository, "get_db_session", side_effect=lambda session=None: nullcontext(session) if session is not None else database.sessions())
    mocker.patch("infrastructure.rdb.conversation_projection.tenant_membership_matches",
        side_effect=lambda session, user, tenant: (user, tenant) == ("actor", "tenant"))
    mocker.patch.object(projection_store, "touch_conversation_activity")
    return database.sessions


def project(checkpoint=None, **changes):
    return projection_store.persist_assistant_run_batch(**{
        "message_id": 63, "conversation_id": 42, "message_content": "CURRENT_RAW" * 10000,
        "terminal_status": "completed", "message_units": [], "search_records": [], "image_urls": [],
        "skill_files": [], "automation_proposals": [], "user_id": "actor", "tenant_id": "tenant",
        "projection_run_id": "a" * 32, "history_checkpoints": [checkpoint or proposal()], **changes})


def checkpoints(sessions):
    with sessions() as session:
        return list(session.execute(select(ConversationMessageUnit.message_id, ConversationMessageUnit.unit_content)
            .where(ConversationMessageUnit.unit_type == "history_summary")
            .order_by(ConversationMessageUnit.unit_id)))


def prepared_bytes(history):
    prepared = PreparedAgentRun.model_validate({
        "mode": "nexent", "conversation_id": 42, "run_id": "b" * 32,
        "resource": {"agent_id": 7, "version_no": 3, "name": "test", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "revision-1"}},
        "input": {"query": "NEXT_TASK"},
        "historical_context": _prepare_conversation_history(history, "actor", "tenant"),
    })
    return prepared.model_dump_json().encode()


@pytest.mark.parametrize("estimates", [{}, {"history_tokens_before": 100000, "history_tokens_after": 0}])
def test_completed_projection_saves_current_boundary_and_replay_is_idempotent(history_db, mocker, estimates):
    real_save = projection_store.save_history_summary_in_session

    def save(*args, **kwargs):
        parent = args[0].get(ConversationMessage, 63)
        assert parent.status == "completed"
        return real_save(*args, **kwargs)

    save_spy = mocker.patch.object(projection_store, "save_history_summary_in_session", side_effect=save)
    collected = []
    _collect_checkpoint(collected, {
        "status": "accepted", "persist_status": "not_configured", **proposal(**estimates),
    })
    assert project(collected[0]) == {}
    rows = checkpoints(history_db)
    assert len(rows) == 2 and rows[-1].message_id == 63
    payload = json.loads(rows[-1].unit_content)
    assert payload["covered_through_message_id"] == 63
    assert payload["display_in_next_turn"] is True
    assert {key: value for key, value in payload.items() if key.startswith("history_tokens_")} == estimates
    assert project(collected[0]) == {}
    assert save_spy.call_count == 1
    assert len(checkpoints(history_db)) == 2
    with pytest.raises(ValueError):
        project(collected[0], message_content="late conflicting result")
    assert len(checkpoints(history_db)) == 2


def test_next_prepared_contains_summary_suffix_and_preserves_originals(history_db):
    # Baseline represents the same completed round without its checkpoint.
    with history_db() as session:
        parent = session.get(ConversationMessage, 63)
        parent.status, parent.message_content = "completed", "CURRENT_RAW" * 10000
    before = repository.get_historical_context(42, None, "actor", "tenant", before_message_index=4)
    before_wire = prepared_bytes(before)
    with history_db() as session:
        session.get(ConversationMessage, 63).status = "streaming"
    project()
    with history_db() as session:
        session.add_all([
            ConversationMessage(message_id=64, conversation_id=42, message_index=4,
                message_role="user", message_content="UNCOVERED_USER", status="completed",
                created_by="actor", updated_by="actor", delete_flag="N"),
            ConversationMessage(message_id=65, conversation_id=42, message_index=5,
                message_role="assistant", message_content="UNCOVERED_ANSWER", status="completed",
                created_by="actor", updated_by="actor", delete_flag="N"),
        ])
    after = repository.get_historical_context(42, None, "actor", "tenant", before_message_index=6)
    after_wire = prepared_bytes(after)
    assert after["history_summary"]["covered_through_message_id"] == 63
    assert [turn["assistant_message_id"] for turn in after["conversation_turns"]] == [65]
    assert len(after_wire) < len(before_wire) // 10
    assert b"WHOLE_TURN" in after_wire and b"UNCOVERED_ANSWER" in after_wire and b"CURRENT_RAW" not in after_wire
    with history_db() as session:
        assert session.get(ConversationMessage, 63).message_content == "CURRENT_RAW" * 10000
        assert session.get(ConversationMessage, 61).message_content == "HISTORY_RAW" * 10000
    assert repository.get_historical_context(42, None, "actor", "foreign", before_message_index=6) is None


@pytest.mark.parametrize("change", [
    {"terminal_status": "failed"}, {"terminal_status": "stopped"},
    {"message_units": [{"unit_index": 0, "unit_type": "human_interaction", "unit_content": "waiting"}]},
])
def test_non_completed_turn_never_advances_checkpoint(history_db, change):
    project(**change)
    assert len(checkpoints(history_db)) == 1


@pytest.mark.parametrize("change", [
    {"history_tail_message_id": 60}, {"history_tail_message_id": None},
    {"previous_summary_unit_id": None}, {"previous_summary_unit_id": 999},
])
def test_stale_fork_or_checkpoint_cannot_claim_current_turn(history_db, change):
    project(proposal(**change))
    assert len(checkpoints(history_db)) == 1


def test_transaction_failure_rolls_back_status_checkpoint_and_receipt(history_db, mocker):
    mocker.patch.object(projection_store, "touch_conversation_activity", side_effect=ValueError("commit rejected"))
    with pytest.raises(ValueError, match="commit rejected"):
        project()
    assert len(checkpoints(history_db)) == 1
    with history_db() as session:
        assert session.get(ConversationMessage, 63).status == "streaming"
        assert list(session.scalars(select(ConversationProjectionReceipt))) == []


def test_projection_preserves_old_and_current_candidate_contracts():
    collected = []
    _collect_checkpoint(collected, {"status": "accepted", "persist_status": "not_configured", **proposal()})
    _collect_checkpoint(collected, {"status": "accepted", "persist_status": "not_configured",
        "summary": {"markdown": "old"}, "covered_through_message_id": 61})
    assert collected == [proposal(), {"summary": {"markdown": "old"}, "covered_through_message_id": 61}]


def test_legacy_current_boundary_is_saved_only_after_parent_completion(history_db):
    project({"summary": {"markdown": "LEGACY_CURRENT"}, "covered_through_message_id": 63,
             "previous_summary_unit_id": 1})
    assert len(checkpoints(history_db)) == 2



@pytest.mark.asyncio
@pytest.mark.parametrize("metrics_status", ["valid", "invalid", "absent"])
async def test_runtime_commits_terminal_output_once_and_reuses_receipt(history_db, mocker, metrics_status):
    from datetime import datetime, timezone

    from starlette.responses import StreamingResponse

    from agentos.protocol import AgentRunReference
    from infrastructure.agentos_identity import ServicePrincipal
    from infrastructure.rdb.conversation_admission_state import PreparedTurn
    from runtime.agentos.conversation import projection as conversation_projection

    reference = AgentRunReference(conversation_id=42, run_id="c" * 32)
    actor = ServicePrincipal("actor", "tenant")
    turn = PreparedTurn(reference, actor.user_id, actor.tenant_id, 3, 63, datetime.now(timezone.utc))
    mocker.patch.object(metrics_store, "get_db_session", side_effect=history_db)
    pending = {"schema_version": 1, "run_id": reference.run_id, "usage": {"coverage": {}},
               "context": {}, "compaction": {}} if metrics_status == "valid" else {"run_id": reference.run_id}

    async def frames():
        yield f"id: {reference.run_id}:1\nevent: agentos_observer\ndata: "
        yield '{"type":"final_answer","content":"complete"}\n\n'
        if metrics_status != "absent":
            yield f"id: {reference.run_id}:2\nevent: agentos_observer\ndata: "
            yield json.dumps({"type": "turn_metrics_pending", "content": pending}) + "\n\n"
        terminal_index = 2 if metrics_status == "absent" else 3
        yield f"id: {reference.run_id}:{terminal_index}\nevent: agentos_terminal\ndata: "
        yield '{"status":"completed"}\n\n'

    async def storage(_name, function, *args, **kwargs):
        if function is not conversation_projection.store.close_turn:
            return function(*args, **kwargs)

    mocker.patch.object(conversation_projection, "_io", side_effect=storage)
    replay = mocker.patch.object(conversation_projection, "resume_run", return_value=StreamingResponse(frames()))
    ack = mocker.patch.object(conversation_projection, "acknowledge_projection")

    metrics = await conversation_projection.finish_projection(turn, actor)
    assert await conversation_projection.finish_projection(turn, actor) == metrics
    persisted = metrics_store.read_turn_metrics(reference, actor.user_id, actor.tenant_id)
    if metrics_status == "valid":
        assert metrics["run_id"] == reference.run_id
        assert persisted == {"assistant_message_id": 63, "turn_metrics": metrics}
    else:
        assert metrics is None
        assert persisted is (True if metrics_status == "absent" else None)

    with history_db() as session:
        parent = session.get(ConversationMessage, 63)
        receipts = session.scalars(select(ConversationProjectionReceipt).where(
            ConversationProjectionReceipt.run_id == reference.run_id,
        )).all()
        assert (parent.status, parent.message_content) == ("completed", "complete")
        assert len(receipts) == 1 and receipts[0].message_id == 63
    replay.assert_awaited_once()
    assert ack.await_count == 2


@pytest.mark.parametrize("terminal_status, previous_summary, covered_message, persists", [
    ("completed", 1, 67, True),
    ("failed", 1, 67, False),
    ("stopped", 1, 67, False),
    ("completed", None, 67, False),
    ("completed", 1, 61, False),
])
def test_recovery_checkpoint_saves_only_the_current_completed_prefix(
    history_db, terminal_status, previous_summary, covered_message, persists,
):
    with history_db() as session:
        session.get(ConversationMessage, 62).message_index = 4
        session.get(ConversationMessage, 63).message_index = 5
        session.add_all([
            ConversationMessage(message_id=66, conversation_id=42, message_index=2,
                message_role="user", message_content="COVERED_USER", status="completed",
                created_by="actor", updated_by="actor", delete_flag="N"),
            ConversationMessage(message_id=67, conversation_id=42, message_index=3,
                message_role="assistant", message_content="COVERED_ANSWER", status="completed",
                created_by="actor", updated_by="actor", delete_flag="N"),
        ])
    candidate = {"summary": {"markdown": "RECOVERED_PREFIX"}, "covered_through_message_id": covered_message,
                 "previous_summary_unit_id": previous_summary, "trigger": "provider_overflow_recovery"}
    project(candidate, terminal_status=terminal_status)
    rows = checkpoints(history_db)
    assert len(rows) == (2 if persists else 1)
    if persists:
        assert rows[-1].message_id == 67
        history = repository.get_historical_context(42, None, "actor", "tenant", before_message_index=6)
        assert history["history_summary"]["summary"] == {"markdown": "RECOVERED_PREFIX"}
        assert [turn["assistant_message_id"] for turn in history["conversation_turns"]] == [63]
        assert history["conversation_turns"][0]["user_message"] == "CURRENT_TASK"
