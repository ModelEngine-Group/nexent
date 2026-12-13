# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Personal conversation pin persistence with real SQLAlchemy expressions."""

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.dml import Update

from contracts.errors.exceptions import ConversationNotFoundError
from management.db.conversation import pins as pins

STAMP = datetime(2026, 10, 1, tzinfo=timezone.utc)
NEW_STAMP = datetime(2026, 10, 2, tzinfo=timezone.utc)


def sql(statement):
    return str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


@pytest.fixture
def session(monkeypatch):
    value = MagicMock()

    @contextmanager
    def get_session():
        yield value

    monkeypatch.setattr(pins, "get_db_session", get_session)
    return value


def conversation(stamp=STAMP):
    return SimpleNamespace(conversation_id=42, conversation_title="History", agent_id=3,
                           workbench_pinned_at=stamp, created_by="user", update_time=STAMP, last_activity_time=None)


def result_row(record, conversation_type="workbench"):
    return record, 1234.9, 4567.8, conversation_type


@pytest.mark.parametrize("conversation_type", ["workbench", "agent_chat"])
def test_list_serializes_metadata_and_filters_owned_active_pins(session, conversation_type):
    session.execute.return_value = [result_row(conversation(), conversation_type)]
    assert pins.list_workbench_pins("user", "tenant") == [{
        "conversation_id": 42, "conversation_title": "History", "agent_id": 3,
        "conversation_type": conversation_type,
        "create_time": 1234, "update_time": 4567, "last_activity_time": 1234, "pinned_at": STAMP.isoformat(),
    }]
    query = sql(session.execute.call_args.args[0])
    for predicate in ("created_by = 'user'", "delete_flag = 'N'",
                      "workbench_pinned_at IS NOT NULL"):
        assert predicate in query
    assert (
        "NOT (NOT (nexent.conversation_record_t.workbench_config IS NOT NULL AND "
        "nexent.conversation_record_t.workbench_config != 'null'::jsonb) AND (EXISTS"
    ) in query
    assert "system_key = 'nl2agent_main'" in query
    assert "CASE WHEN" in query and "THEN 'workbench' ELSE 'agent_chat' END" in query
    assert "nl2agent_main" in query and "nl2skill_main" in query
    assert "agent_origin = 'SYSTEM'" in query
    assert "JOIN" not in query and "conversation_workbench_pin_t" not in query
    assert "ORDER BY nexent.conversation_record_t.workbench_pinned_at DESC, nexent.conversation_record_t.conversation_id DESC" in query
    session.add.assert_not_called()


def test_empty_pin_list_is_empty_without_fake_metadata(session):
    session.execute.return_value = []
    assert pins.list_workbench_pins("user", "tenant") == []


@pytest.mark.parametrize("pinned,stamp", [(True, None), (True, STAMP), (False, STAMP), (False, None)])
@pytest.mark.parametrize("conversation_type", ["workbench", "agent_chat"])
def test_pin_transitions_are_idempotent_and_preserve_activity(session, pinned, stamp, conversation_type):
    record = conversation(stamp)
    changes = pinned != (stamp is not None)
    session.scalar.side_effect = [record, NEW_STAMP] if pinned and changes else [record]

    def execute(statement, parameters=None):
        if parameters is not None:
            return None
        if isinstance(statement, Update):
            values = statement.compile().params
            record.workbench_pinned_at = values["workbench_pinned_at"]
            assert "update_time=nexent.conversation_record_t.update_time" in sql(statement)
            assert "updated_by" not in str(statement)
            return None
        return [result_row(record, conversation_type)] if record.workbench_pinned_at is not None else []

    session.execute.side_effect = execute
    result = pins.set_workbench_pin(42, pinned, "user", "tenant")
    lock = session.execute.call_args_list[0]
    assert "pg_advisory_xact_lock(hashtextextended(:scope, 0))" in str(lock.args[0])
    assert json.loads(lock.args[1]["scope"].removeprefix("workbench-pins:")) == ["user"]
    ownership = sql(session.scalar.call_args_list[0].args[0])
    assert "conversation_id = 42" in ownership and "created_by = 'user'" in ownership
    assert "workbench_config IS NOT NULL" not in ownership
    assert "delete_flag = 'N'" in ownership
    assert ownership.endswith("FOR UPDATE")
    writes = [c.args[0] for c in session.execute.call_args_list if isinstance(c.args[0], Update)]
    assert len(writes) == int(changes)
    if changes:
        assert "conversation_id = 42" in sql(writes[0]) and "created_by = 'user'" in sql(writes[0])
    if pinned and changes:
        clock = sql(session.scalar.call_args_list[1].args[0])
        assert "greatest(timezone('UTC', clock_timestamp())," in clock
        assert "max(nexent.conversation_record_t.workbench_pinned_at)" in clock
        assert "INTERVAL '1 microsecond'" in clock and "created_by = 'user'" in clock
    assert record.update_time == STAMP
    assert record.workbench_pinned_at == ((NEW_STAMP if changes else stamp) if pinned else None)
    assert ([item["pinned_at"] for item in result] == [record.workbench_pinned_at.isoformat()]) if pinned else result == []
    session.add.assert_not_called()


@pytest.mark.parametrize("pinned", [True, False])
def test_missing_or_inaccessible_conversation_never_writes(session, pinned):
    session.scalar.return_value = None
    with pytest.raises(ConversationNotFoundError):
        pins.set_workbench_pin(42, pinned, "user", "tenant")
    session.scalar.assert_called_once()
    assert session.execute.call_count == 1


def test_database_update_failure_propagates_without_returning_success(session):
    session.scalar.side_effect = [conversation(None), NEW_STAMP]
    session.execute.side_effect = [None, RuntimeError("controlled database failure")]
    with pytest.raises(RuntimeError, match="controlled database failure"):
        pins.set_workbench_pin(42, True, "user", "tenant")
    assert session.execute.call_count == 2


def test_naive_utc_activity_epoch_never_uses_the_process_timezone(session):
    class StoredTime(datetime):
        def timestamp(self):
            assert self.tzinfo is not None, "Naive storage time must be assigned UTC first"
            return super().timestamp()

    record = conversation()
    record.last_activity_time = StoredTime(2026, 10, 1, 0, 0, 0, 123456)
    session.execute.return_value = [result_row(record)]
    result = pins.list_workbench_pins("user", "tenant")
    assert result[0]["last_activity_time"] == int(STAMP.timestamp() * 1000) + 123



def test_conversation_time_columns_all_use_native_timestamp():
    assert not [column.name for column in pins.ConversationRecord.__table__.columns
                if getattr(column.type, "timezone", False)]


def test_naive_pin_iso_response_explicitly_uses_utc(session):
    class StoredTime(datetime):
        def isoformat(self, *args, **kwargs):
            assert self.tzinfo is not None, "Native pin storage must be assigned UTC before serialization"
            return super().isoformat(*args, **kwargs)

    record = conversation(StoredTime(2026, 10, 21, 2, 3, 4, 123456))
    session.execute.return_value = [result_row(record)]
    result = pins.list_workbench_pins("user", "tenant")
    assert result[0]["pinned_at"] == "2026-10-21T02:03:04.123456+00:00"
