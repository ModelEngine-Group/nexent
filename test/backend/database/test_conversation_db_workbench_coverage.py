# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


conversation_db = __import__(
    "management.db.conversation.repository", fromlist=["create_conversation"]
)


def _session(monkeypatch):
    session = MagicMock()

    @contextmanager
    def get_session():
        yield session

    monkeypatch.setattr(conversation_db, "get_db_session", get_session)
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(
        conversation_db, "get_config_snapshot", lambda: system_config_snapshot()
    )
    return session


def test_create_conversation_persists_initial_workbench_version(monkeypatch):
    session = _session(monkeypatch)
    insert_values = {}

    class InsertStatement:
        def values(self, **values):
            insert_values.update(values)
            return self

        def returning(self, *_columns):
            return self

    monkeypatch.setattr(conversation_db, "insert", lambda _model: InsertStatement())
    record = SimpleNamespace(
        conversation_id=42,
        conversation_title="Workbench",
        agent_id=7,
        chat_mode="execution",
        knowledge_scope=None,
        runtime_metadata={},
        runtime_metadata_version=0,
        workbench_config={"schema_version": 4, "mode": "single_agent_chat"},
        workbench_config_version=1,
        create_time=1000,
        update_time=1000,
    )
    session.execute.return_value.fetchone.return_value = record

    preferences = {"17": {"temperature": 0, "enable_thinking": False}}
    result = conversation_db.create_conversation(
        "Workbench",
        "user-a",
        agent_id=7,
        workbench_config={"schema_version": 4, "mode": "single_agent_chat"},
        model_parameter_preferences=preferences,
        selected_model_id=17,
    )

    assert result["workbench_config_version"] == 1
    assert result["workbench_config"]["mode"] == "single_agent_chat"
    assert insert_values["workbench_config_version"] == 1
    assert insert_values["selected_model_id"] == 17
    assert insert_values["model_parameter_preferences"] == preferences
    assert insert_values["model_parameter_preferences"] is not preferences
    assert "model_parameter_preferences_version" not in insert_values
    assert insert_values["workbench_config"] == {
        "schema_version": 4,
        "mode": "single_agent_chat",
    }


@pytest.mark.parametrize(
    "function_name",
    ["replace_conversation_workbench_config", "replace_conversation_workbench_and_metadata"],
)
def test_workbench_replacement_requires_owned_conversation(
    monkeypatch, function_name
):
    session = _session(monkeypatch)
    session.scalars.return_value.first.return_value = None
    function = getattr(conversation_db, function_name)
    common = {
        "conversation_id": 42,
        "user_id": "user-a",
        "config": {"schema_version": 4, "mode": "generic_chat"},
    }

    with pytest.raises(conversation_db.ConversationNotFoundError):
        if function_name.endswith("and_metadata"):
            function(
                **common,
                expected_config_version=0,
                metadata={},
                expected_metadata_version=0,
            )
        else:
            function(**common, expected_version=0)


def test_creation_topology_accepts_same_creation_mode():
    record = SimpleNamespace(
        workbench_config={"schema_version": 4, "mode": "skill_create"}
    )

    conversation_db._assert_workbench_topology(
        record, {"schema_version": 4, "mode": "skill_create"}
    )


def test_conversation_list_rejects_unknown_origin():
    with pytest.raises(ValueError, match="Invalid conversation type"):
        conversation_db.get_conversation_list_page(
            "user-a", 1000, 500, conversation_type="unknown"
        )


@pytest.mark.parametrize("rowcount, expected", [(1, True), (0, False)])
def test_rebind_conversation_agent_id_reports_compare_and_swap_result(
    monkeypatch, rowcount, expected
):
    session = _session(monkeypatch)
    session.execute.return_value.rowcount = rowcount

    assert (
        conversation_db.rebind_conversation_agent_id(42, 7, 8, "user-a")
        is expected
    )


@pytest.mark.parametrize("joint", [False, True])
@pytest.mark.parametrize("changed", [False, True])
def test_persisted_workbench_contract_roundtrips_for_replacement(monkeypatch, joint, changed):
    from copy import deepcopy
    from contracts.agent.requests import WorkbenchSessionConfig

    current = WorkbenchSessionConfig(mode="generic_chat").model_dump(mode="json")
    proposed = WorkbenchSessionConfig(mode="generic_chat", requested_output_tokens=17 if changed else None).model_dump(mode="json")
    assert current["schema_version"] == proposed["schema_version"] == 4
    record = SimpleNamespace(workbench_config=deepcopy(current), workbench_config_version=2,
                             runtime_metadata={"label": "old"}, runtime_metadata_version=5,
                             agent_id=7, knowledge_scope=None)
    session = _session(monkeypatch)
    session.scalars.return_value.first.return_value = record
    if joint:
        result = conversation_db.replace_conversation_workbench_and_metadata(
            42, "owner", proposed, 2, {"label": "new"}, 5,
        )
        assert result["runtime_metadata"] == {"label": "new"}
        assert result["runtime_metadata_version"] == 6
    else:
        result = conversation_db.replace_conversation_workbench_config(42, "owner", proposed, 2, only_if_changed=True)
        assert record.runtime_metadata_version == 5
    assert result["workbench_config"] == proposed
    assert result["workbench_config_version"] == 2 + int(changed)
    assert session.flush.call_count == int(joint or changed)


def test_unmigrated_workbench_schema_requires_the_session_migration():
    from contracts.errors.exceptions import WorkbenchError

    with pytest.raises(WorkbenchError) as failure:
        conversation_db._assert_workbench_topology(
            SimpleNamespace(workbench_config={"schema_version": 3, "mode": "generic_chat"}),
            {"schema_version": 4, "mode": "generic_chat"})
    assert failure.value.code == "WORKBENCH_CONVERSATION_REQUIRED"
