# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from contracts.conversation import decode_history_cursor, encode_history_cursor
from contracts.errors.exceptions import AutomationNotFoundError
from management.api.conversation import conversation_management as api
from management.db.conversation.repository import _select_branch_turn_rows
from management.services.automation import service as automation


@pytest.mark.parametrize("turn", [-(2**30), 0, 42, 2**32 - 1])
def test_history_cursor_round_trip(turn):
    cursor = encode_history_cursor(47, turn)
    assert decode_history_cursor(47, cursor) == turn
    with pytest.raises(ValueError, match="Invalid conversation history cursor"):
        decode_history_cursor(48, cursor)


@pytest.mark.asyncio
async def test_history_cursor_dispatch_and_legacy_contract(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    history = mocker.patch.object(api, "get_conversation_history_service", return_value=[{"message": []}])
    response = await api.get_conversation_history_endpoint(8)
    assert response.data == [{"message": []}]
    history.assert_called_once_with(8, "owner")

    history.reset_mock()
    await api.get_conversation_history_endpoint(8, cursor=encode_history_cursor(8, 12))
    history.assert_called_once_with(8, "owner", turn_limit=20, before_turn=12)

    history.reset_mock()
    with pytest.raises(HTTPException) as error:
        await api.get_conversation_history_endpoint(8, cursor="invalid")
    assert error.value.status_code == 400
    history.assert_not_called()


@pytest.mark.parametrize("message_id", [None, 553])
def test_result_loads_only_the_linked_reply(mocker, message_id):
    run = {"task_id": 5, "conversation_id": 7, "assistant_message_id": message_id}
    get_run = mocker.patch.object(automation.agent_automation_db, "get_run", return_value=run)
    mocker.patch.object(automation.agent_automation_db, "get_task", return_value={"conversation_id": 7})
    message = {"role": "assistant", "message_id": message_id, "message": "Saved answer"}
    read = mocker.patch.object(automation, "get_conversation_history_service", return_value=[{"message": [message]}])

    result = automation.agent_automation_facade.get_run_result(9, "tenant", "owner")

    get_run.assert_called_once_with(9, "tenant", "owner")
    if message_id is None:
        assert result is None
        read.assert_not_called()
    else:
        assert result == message
        read.assert_called_once_with(7, "owner", assistant_message_id=553)


def test_result_rejects_a_run_outside_the_bound_conversation(mocker):
    mocker.patch.object(automation.agent_automation_db, "get_run", return_value={
        "task_id": 5, "conversation_id": 7, "assistant_message_id": 553,
    })
    mocker.patch.object(automation.agent_automation_db, "get_task", return_value={"conversation_id": 999})
    read = mocker.patch.object(automation, "get_conversation_history_service")

    with pytest.raises(AutomationNotFoundError):
        automation.agent_automation_facade.get_run_result(9, "tenant", "owner")
    read.assert_not_called()


def test_branch_uses_the_first_loaded_user_to_resolve_relative_turn():
    rows = [
        SimpleNamespace(message_id=message_id, message_index=position, message_role=role)
        for message_id, position, role in [
            (1, 0, "user"), (2, 1, "assistant"), (3, 8, "user"), (4, 9, "assistant"),
            (5, 9, "assistant"), (6, 14, "user"), (7, 15, "assistant"),
        ]
    ]

    assert _select_branch_turn_rows(rows, 1) == rows[:2]
    result = _select_branch_turn_rows(rows, 1, source_message_id=4, first_user_message_id=3)
    assert [row.message_id for row in result] == [1, 2, 3, 4]
    live_result = _select_branch_turn_rows(rows, 2, answer_index=1, first_user_message_id=3)
    assert [row.message_id for row in live_result] == [1, 2, 3, 5, 6, 7]
    with pytest.raises(ValueError, match="first_user_message_id"):
        _select_branch_turn_rows(rows, 1, first_user_message_id=4)


def test_question_directory_preserves_scoped_cursor(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    read = mocker.patch.object(api, "list_conversation_questions", return_value=([{"message_id": 71}], 12))
    result = api.get_conversation_questions_endpoint(8, cursor=encode_history_cursor(8, 50))
    read.assert_called_once_with(8, "owner", 40, 50)
    assert result.data["items"] == [{"message_id": 71}]
    assert decode_history_cursor(8, result.data["next_cursor"]) == 12
    with pytest.raises(HTTPException) as error:
        api.get_conversation_questions_endpoint(9, cursor=result.data["next_cursor"])
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_question_window_uses_one_target_history_query(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    read = mocker.patch.object(api, "get_conversation_history_service", return_value=[{"message": []}])
    result = await api.get_conversation_history_endpoint(8, around_message_id=52)
    assert result.data == [{"message": []}]
    read.assert_called_once_with(8, "owner", around_message_id=52)
