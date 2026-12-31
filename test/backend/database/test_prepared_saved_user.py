# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preserve an owned saved user turn while Management accepts its execution."""

from infrastructure.rdb import conversation_admission_state
import json
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import JSON, DefaultClause, MetaData, create_engine, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from agentos.protocol import AgentRunReference
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from infrastructure.rdb.agent_execution import AgentExecution
from infrastructure.rdb import conversation_admission_state as shared_admission
from infrastructure.rdb import conversation_staging
from infrastructure.rdb.agent_admission import AdmissionScopeError, ConversationRunAdmission
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from management.db.conversation import prepared_turn as store


@pytest.fixture
def database(mocker):
    schema = ConversationMessage.__table__.schema
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {schema: None}})
    metadata = MetaData()
    for model in (ConversationRecord, ConversationMessage, ConversationRunAdmission, AgentExecution):
        copied = model.__table__.to_metadata(metadata, schema=None)
        for column in copied.c:
            if isinstance(column.type, JSONB):
                column.type = JSON()
                if column.server_default is not None:
                    column.server_default = DefaultClause(text(str(column.server_default.arg).replace("::jsonb", "")))
    metadata.create_all(engine)

    @contextmanager
    def sessions():
        with Session(engine) as session, session.begin():
            yield session

    mocker.patch.object(store, "get_db_session", sessions)
    mocker.patch.object(store, "tenant_membership_matches", side_effect=lambda session, user, tenant: (user, tenant) == ("actor", "tenant"))
    mocker.patch.object(shared_admission, "get_db_session", sessions)
    mocker.patch.object(shared_admission, "tenant_membership_matches", store.tenant_membership_matches)
    mocker.patch.object(conversation_staging, "get_db_session", sessions)
    mocker.patch.object(conversation_staging, "tenant_membership_matches", store.tenant_membership_matches)
    quota = mocker.patch.object(conversation_staging, "_enforce_conversation_turn_limit")
    mocker.patch.object(conversation_staging, "_lock_conversation_limit_scope")
    mocker.patch.object(store, "_lock_conversation_limit_scope")
    clarification = mocker.patch.object(conversation_staging, "_resolve_clarification_response",
                                        side_effect=AssertionError("saved twice"))
    creates = []

    def create(db_session, message, user, *, status="completed", streaming_owner=None, message_source="CHAT"):
        role = message["role"]
        assert (status, streaming_owner) == (("completed", None) if role == "user" else ("streaming", "management"))
        message_id = 60 if role == "user" else 61
        creates.append(message)
        db_session.add(ConversationMessage(
            message_id=message_id, conversation_id=message["conversation_id"], message_index=message["message_idx"],
            message_role=role, message_content=message["content"], message_source=message_source, status=status,
            streaming_owner=streaming_owner, created_by=user, updated_by=user, delete_flag="N",
        ))
        db_session.flush()
        return message_id

    mocker.patch.object(shared_admission, "insert_conversation_message", side_effect=create)
    with sessions() as session:
        session.add(ConversationRecord(conversation_id=42, created_by="actor", delete_flag="N"))
        session.add(ConversationMessage(
            message_id=23, conversation_id=42, message_index=0, message_role="user", status="completed",
            message_content="hello", minio_files=json.dumps([{"name": "file.txt"}]), message_source="CHAT",
            created_by="actor", updated_by="actor", delete_flag="N",
        ))
        session.add(ConversationRunAdmission(
            scope_sha256="scope", run_id="a" * 32, request_sha256="fingerprint", status="pending",
            created_by="actor", updated_by="actor", tenant_id="tenant", delete_flag="N",
        ))
    yield SimpleNamespace(sessions=sessions, creates=creates, quota=quota, clarification=clarification)
    engine.dispose()


def saved():
    return store.read_saved_user_turn(42, "actor", "tenant", 0, "hello", [{"name": "file.txt"}])


@pytest.mark.parametrize("config", [None, {}, {"schema_version": 4, "mode": "generic_chat"}])
def test_staged_conversation_stores_missing_workbench_config_as_sql_null(database, mocker, config):
    mocker.patch.object(conversation_staging, "enforce_user_conversation_limit")
    mocker.patch.object(conversation_staging, "seed_conversation")
    with database.sessions() as session:
        conversation_staging._create_staged_conversation(
            "History", "actor", agent_id=7, chat_mode="execution", workbench_config=config,
            knowledge_scope=None, reserved_conversation_id=43, db_session=session,
        )
        saved_config, version, is_sql_null = session.execute(select(
            ConversationRecord.workbench_config,
            ConversationRecord.workbench_config_version,
            ConversationRecord.workbench_config.is_(None),
        ).where(ConversationRecord.conversation_id == 43)).one()

    assert (saved_config, version, is_sql_null) == (config, int(config is not None), config is None)


def stage(source):
    return store.stage_turn(
        "scope", AgentRunReference(conversation_id=42, run_id="a" * 32), "actor", "tenant", 0,
        {"query": "hello", "minio_files": [{"name": "file.txt"}], "agent_id": 7, "chat_mode": "execution",
         "clarification_response": {"already": "persisted"}}, saved_user=source,
    )


def test_confirmation_keeps_new_user_identity_and_metrics_start_on_reentry(database):
    turn = store.stage_turn(
        "scope", AgentRunReference(conversation_id=42, run_id="a" * 32), "actor", "tenant", 2,
        {"query": "hello", "minio_files": None, "agent_id": 7, "chat_mode": "execution", "metrics_started_ns": 12345},
    )

    assert turn.source_user_message_id is None
    confirmed = store.confirm_turn(turn)
    assert confirmed.source_user_message_id == 60
    assert confirmed.metrics_started_ns == 12345
    assert store.confirm_turn(turn) == confirmed
    assert store.pending_turn(42, "actor", "tenant") == confirmed
    with database.sessions() as session:
        rows = session.scalars(select(ConversationMessage).order_by(ConversationMessage.message_index)).all()
        assert [(row.message_id, row.message_role, row.message_index) for row in rows] == [
            (23, "user", 0), (60, "user", 2), (61, "assistant", 3),
        ]


@pytest.mark.parametrize("source", ["CHAT", "AUTOMATION"])
def test_confirm_saved_user_creates_one_adjacent_assistant_and_is_idempotent(database, source):
    with database.sessions() as session:
        session.get(ConversationMessage, 23).message_source = source
    original = saved()
    assert (original.message_id, original.message_index, original.message_source) == (23, 0, source)
    turn = stage(original)
    first = store.confirm_turn(turn)
    second = store.confirm_turn(turn)
    assert first.assistant_message_id == second.assistant_message_id == 61
    assert first.message_source == second.message_source == source
    assert first.message_index == 1
    with database.sessions() as session:
        rows = session.scalars(select(ConversationMessage).order_by(ConversationMessage.message_index)).all()
        assert [(row.message_id, row.message_role, row.message_source) for row in rows] == [
            (23, "user", source), (61, "assistant", source),
        ]
    assert len(database.creates) == 1
    database.quota.assert_not_called()
    database.clarification.assert_not_called()
    # Retrying the signed request can still locate its already answered source.
    assert saved() == original


@pytest.mark.parametrize("source", ["CHAT", "AUTOMATION"])
def test_pending_old_marker_recovers_its_reserved_assistant_origin(database, source):
    with database.sessions() as session:
        session.get(ConversationMessage, 23).message_source = source
    store.confirm_turn(stage(saved()))
    with database.sessions() as session:
        session.get(ConversationRunAdmission, "scope").prepared_user_turn = None
    assert store.pending_turn(42, "actor", "tenant").message_source == source


@pytest.mark.parametrize("user,tenant", [("other", "tenant"), ("actor", "other")])
def test_foreign_saved_turn_is_rejected_before_staging(database, user, tenant):
    with pytest.raises(AdmissionScopeError):
        store.read_saved_user_turn(42, user, tenant, 0, "hello", [{"name": "file.txt"}])
    assert database.creates == []


@pytest.mark.parametrize("change", ["text", "files", "source", "deleted", "position", "assistant"])
def test_saved_user_changes_before_confirmation_never_create_an_assistant(database, change):
    turn = stage(saved())
    with database.sessions() as session:
        row = session.get(ConversationMessage, 23)
        if change == "text":
            row.message_content = "changed"
        elif change == "files":
            row.minio_files = "[]"
        elif change == "source":
            row.message_source = "AUTOMATION"
        elif change == "deleted":
            row.delete_flag = "Y"
        elif change == "position":
            row.message_index = 2
        else:
            session.add(ConversationMessage(
                message_id=60, conversation_id=42, message_index=1, message_role="assistant",
                created_by="actor", delete_flag="N",
            ))
    with pytest.raises(store.PreparedTurnConflict):
        store.confirm_turn(turn)
    assert database.creates == []


def test_same_saved_user_cannot_stage_two_runs(database):
    source = saved()
    first = stage(source)
    with pytest.raises(store.PreparedTurnConflict):
        stage(source)
    assert store.confirm_turn(first).assistant_message_id == 61
    assert len(database.creates) == 1


def test_source_id_resolves_its_actual_position_and_enforces_scope(database):
    with database.sessions() as session:
        session.get(ConversationMessage, 23).message_index = 8
        session.add(ConversationRecord(conversation_id=43, created_by="actor", delete_flag="N"))
    assert store.read_saved_user_turn_by_id(42, "actor", "tenant", 23, "hello", [{"name": "file.txt"}]).message_index == 8
    with pytest.raises(AdmissionScopeError):
        store.read_saved_user_turn_by_id(42, "actor", "other", 23, "hello", [{"name": "file.txt"}])
    with pytest.raises(store.PreparedTurnConflict):
        store.read_saved_user_turn_by_id(43, "actor", "tenant", 23, "hello", [{"name": "file.txt"}])


@pytest.fixture
def answered_source(database, mocker):
    mocker.patch.object(shared_admission, "lock_conversation_limit_scope")
    with database.sessions() as session:
        session.add_all([
            ConversationMessage(
                message_id=24, conversation_id=42, message_index=1, message_role="assistant",
                message_content="original answer", message_source="CHAT", status="stopped",
                created_by="actor", updated_by="actor", delete_flag="N",
            ),
            ConversationMessage(
                message_id=25, conversation_id=42, message_index=2, message_role="user",
                message_content="hello", message_source="CHAT", status="completed",
                created_by="actor", updated_by="actor", delete_flag="N",
            ),
        ])
    return database


def explicit_retry(tenant="tenant", index=0):
    return conversation_admission_state.read_retry_user_turn(42, "actor", tenant, 23, index, "hello", [{"name": "file.txt"}])


def stage_retry(source):
    return store.stage_turn(
        "scope", AgentRunReference(conversation_id=42, run_id="a" * 32), "actor", "tenant", 0,
        {"query": "hello", "minio_files": [{"name": "file.txt"}], "agent_id": 7, "chat_mode": "execution"},
        saved_user=source, retry_user=True,
    )


def test_explicit_retry_stages_an_assistant_sibling_for_the_original_user(answered_source):
    source = explicit_retry()
    turn = stage_retry(source)
    confirmed = store.confirm_turn(turn)
    assert confirmed.source_user_message_id == 23
    assert confirmed.message_index == 1
    assert store.confirm_turn(turn).assistant_message_id == confirmed.assistant_message_id
    with answered_source.sessions() as session:
        rows = session.scalars(select(ConversationMessage).order_by(ConversationMessage.message_id)).all()
        assert [(row.message_id, row.message_role, row.message_index) for row in rows] == [
            (23, "user", 0), (24, "assistant", 1), (25, "user", 2), (61, "assistant", 1),
        ]
    answered_source.quota.assert_not_called()


@pytest.mark.parametrize("legacy", [False, True])
def test_retry_reads_the_original_scoped_turn_time(answered_source, legacy):
    original_time = "2026-12-21T23:55:00+08:00"
    with answered_source.sessions() as session:
        for scope, tenant, source_id, turn_time in (
            ("a", "other", 23, "2026-12-20T10:00:00+08:00"),
            ("b", "tenant", 25, "2026-12-20T10:00:00+08:00"),
            ("c", "tenant", None if legacy else 23, original_time),
            ("d", "tenant", 23, "2026-12-22T10:00:00+08:00"),
        ):
            context = {"memory_turn_time": turn_time}
            if source_id is not None:
                context["source_user_message_id"] = source_id
            session.add(ConversationRunAdmission(
                scope_sha256=scope * 64, tenant_id=tenant, run_id=scope * 32, request_sha256=scope * 64,
                status="admitted", conversation_id=42, created_by="actor", delete_flag="N",
                prepared_assistant_id=24, prepared_user_turn=context,
                create_time=datetime(2026, 12, 21, ord(scope) - ord("a")),
            ))
    assert explicit_retry().memory_turn_time == datetime.fromisoformat(original_time)


def test_explicit_retry_rejects_wrong_scope_and_index(answered_source):
    with pytest.raises(AdmissionScopeError):
        explicit_retry(tenant="other")
    with pytest.raises(AppException, match="Invalid retry target"):
        explicit_retry(index=2)
    assert answered_source.creates == []


def test_explicit_retry_cannot_stage_without_a_saved_source(database):
    with pytest.raises(store.PreparedTurnConflict):
        stage_retry(None)
    assert database.creates == []


@pytest.mark.parametrize(("field", "value"), [("delete_flag", "Y"), ("message_source", "AUTOMATION")])
def test_explicit_retry_rechecks_the_source_before_confirming(answered_source, field, value):
    turn = stage_retry(explicit_retry())
    with answered_source.sessions() as session:
        setattr(session.get(ConversationMessage, 23), field, value)
    with pytest.raises(store.PreparedTurnConflict):
        store.confirm_turn(turn)
    assert answered_source.creates == []


def test_explicit_retry_does_not_convert_unexpected_resolver_errors_to_conflicts(answered_source, mocker):
    turn = stage_retry(explicit_retry())
    error = AppException(ErrorCode.COMMON_EXTERNAL_SERVICE_ERROR, "Retry lookup unavailable")
    mocker.patch.object(shared_admission, "resolve_conversation_retry_user", side_effect=error)

    with pytest.raises(AppException) as exc:
        store.confirm_turn(turn)

    assert exc.value is error
    assert answered_source.creates == []
