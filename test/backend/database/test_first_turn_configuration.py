# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""First-turn configuration cannot change between receipt and confirmation."""

from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select, text

from contracts.errors import exceptions
from infrastructure.rdb import conversation_admission_state as admission


@pytest.mark.parametrize("status,first,expected", [
    ("first_queued", False, True),
    ("first_preparing", False, True),
    ("dispatching", True, True),
    ("dispatching", False, False),
    ("pending", False, False),
    ("admitted", True, False),
    ("stopped", True, False),
    ("rejected", True, False),
])
def test_pending_window_is_scoped_to_the_first_submission(status, first, expected):
    with create_engine("sqlite://").connect() as db:
        db.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
        db.exec_driver_sql("""
            CREATE TABLE nexent.conversation_run_admission_t (
                conversation_id INTEGER, status TEXT, delete_flag TEXT, prepared_user_turn JSON
            )
        """)
        db.execute(text("""
            INSERT INTO nexent.conversation_run_admission_t VALUES
                (8, 'first_queued', 'N', NULL),
                (7, 'first_preparing', 'Y', NULL),
                (7, :status, 'N', :payload)
        """), {"status": status, "payload": '{"first_submission":true}' if first else '{}'})
        assert db.scalar(select(admission.first_turn_pending(7))) is expected


@pytest.fixture
def session(monkeypatch):
    from management.db.conversation import model_preferences, repository

    session = MagicMock()
    for module in (repository, model_preferences):
        monkeypatch.setattr(module, "get_db_session", lambda: nullcontext(session))
    return session


CONFIG = {"schema_version": 4, "mode": "generic_chat", "skill_mounts": []}
EDITED = {**CONFIG, "skill_mounts": [{"skill_id": 7, "config_values": {}}]}


@pytest.mark.parametrize("write", [
    lambda db, _: db.replace_conversation_workbench_config(7, "owner", EDITED, 1),
    lambda db, _: db.replace_conversation_workbench_and_metadata(7, "owner", EDITED, 1, {"k": "v"}, 0),
    lambda db, _: db.resolve_conversation_runtime_metadata(7, "owner", {"k": "v"}, True, 0),
    lambda db, _: db.update_conversation_knowledge_scope(7, {"local": {"mode": "disabled"}}, "owner"),
    lambda _, patch: patch(7, "owner", selected_model_id=9),
    lambda _, patch: patch(7, "owner", outlet_id=9, resolve_values=lambda _: {"temperature": 0}),
], ids=["workbench", "joint", "metadata", "knowledge", "selection", "parameters"])
def test_pending_first_turn_rejects_changes_under_conversation_lock(session, write):
    from management.db.conversation import model_preferences, repository

    record = SimpleNamespace(
        agent_id=5, workbench_config=deepcopy(CONFIG), workbench_config_version=1, knowledge_scope=None,
        runtime_metadata={}, runtime_metadata_version=0, selected_model_id=None, model_parameter_preferences={},
    )
    original = deepcopy(record)
    session.scalars.return_value.first.return_value = record
    session.scalar.return_value = True
    with pytest.raises(exceptions.FirstTurnPendingError):
        write(repository, model_preferences.model_preferences)
    statements = [str(call.args[0]) for call in session.mock_calls if call[0] in ("scalar", "scalars")]
    assert "FOR UPDATE" in statements[0] and "created_by" in statements[0]
    assert "EXISTS" in statements[1] and "FOR UPDATE" not in statements[1]
    assert record == original
    session.flush.assert_not_called()
    session.execute.assert_not_called()


def test_pending_first_turn_allows_reading_model_preferences_without_locking(session):
    from management.db.conversation.model_preferences import model_preferences

    saved = {"selected_model_id": 9, "model_parameter_preferences": {"9": {"temperature": 0}}}
    session.scalars.return_value.first.return_value = SimpleNamespace(**saved)
    session.scalar.return_value = True

    assert model_preferences(7, "owner") == saved
    assert "FOR UPDATE" not in str(session.scalars.call_args.args[0])
    session.scalar.assert_not_called()
    session.flush.assert_not_called()


def test_missing_owned_conversation_skips_admission_check_and_knowledge_update(session):
    from management.db.conversation import repository

    session.scalar.return_value = None
    assert repository.update_conversation_knowledge_scope(7, None, "other-owner") is False
    session.scalar.assert_called_once()
    session.execute.assert_not_called()


def test_first_turn_guard_allows_edits_after_confirmation(session):
    from management.db.conversation import repository

    record = SimpleNamespace(agent_id=5, workbench_config=deepcopy(CONFIG), workbench_config_version=1)
    session.scalars.return_value.first.return_value = record
    session.scalar.return_value = False
    saved = repository.replace_conversation_workbench_config(7, "owner", EDITED, 1)
    assert saved["workbench_config_version"] == 2
    assert saved["workbench_config"]["skill_mounts"] == EDITED["skill_mounts"]


@pytest.mark.parametrize("config", [None, CONFIG])
def test_history_reads_initialization_and_configuration_in_one_snapshot(session, monkeypatch, config):
    from management.db.conversation import repository

    history = {"conversation_id": 7, "workbench_config": config, "first_turn_pending": True, "create_time": 1}
    monkeypatch.setattr(repository, "as_dict", lambda row: row)
    session.execute.return_value.first.return_value = history
    session.execute.return_value.all.return_value = []
    session.scalars.return_value.all.return_value = []
    result = repository.get_conversation_history(7, "owner", turn_limit=20)
    assert result["first_turn_pending"] is True
    sql = str(session.execute.call_args_list[0].args[0])
    assert "EXISTS" in sql and "first_turn_pending" in sql and "workbench_config" in sql
