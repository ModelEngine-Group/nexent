# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from contracts.conversation.messages import BranchConversationRequest, decode_history_cursor, encode_history_cursor
from contracts.errors.exceptions import AutomationNotFoundError, ConversationNotFoundError, UnauthorizedError
from management.api.automation import agent_automation as automation_api
from management.api.conversation import management as api
from management.db.conversation.repository import _select_branch_turn_rows
from management.services.automation import service as automation
from management.services.conversation import service as conversation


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
    get_run = mocker.patch.object(automation.automation_execution, "get_run", return_value=run)
    mocker.patch.object(automation.automation_execution, "get_task", return_value={"conversation_id": 7})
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
    mocker.patch.object(automation.automation_execution, "get_run", return_value={
        "task_id": 5, "conversation_id": 7, "assistant_message_id": 553,
    })
    mocker.patch.object(automation.automation_execution, "get_task", return_value={"conversation_id": 999})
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


@pytest.mark.asyncio
@pytest.mark.parametrize("paging", [
    {"turn_limit": 3}, {"cursor": encode_history_cursor(8, 12)}, {"newer_cursor": encode_history_cursor(8, 12)},
])
async def test_question_window_rejects_pagination_options(mocker, paging):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    read = mocker.patch.object(api, "get_conversation_history_service")

    with pytest.raises(HTTPException) as error:
        await api.get_conversation_history_endpoint(8, around_message_id=52, **paging)

    assert error.value.status_code == 400
    read.assert_not_called()


@pytest.mark.asyncio
async def test_newer_cursor_dispatches_within_the_requested_conversation(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    read = mocker.patch.object(api, "get_conversation_history_service", return_value=[{"message": []}])

    await api.get_conversation_history_endpoint(8, newer_cursor=encode_history_cursor(8, 12))
    read.assert_called_once_with(8, "owner", turn_limit=20, after_turn=12)

    read.reset_mock()
    for options in (
        {"newer_cursor": encode_history_cursor(9, 12)},
        {"newer_cursor": encode_history_cursor(8, 12), "cursor": encode_history_cursor(8, 13)},
    ):
        with pytest.raises(HTTPException) as error:
            await api.get_conversation_history_endpoint(8, **options)
        assert error.value.status_code == 400
    read.assert_not_called()


@pytest.mark.asyncio
async def test_question_window_returns_404_when_no_owned_target_exists(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    mocker.patch.object(api, "get_conversation_history_service", return_value=[])

    with pytest.raises(HTTPException) as error:
        await api.get_conversation_history_endpoint(8, around_message_id=52)

    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_explicit_page_limit_is_used_with_or_without_a_cursor(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    read = mocker.patch.object(api, "get_conversation_history_service", return_value=[])

    await api.get_conversation_history_endpoint(8, turn_limit=5)
    read.assert_called_once_with(8, "owner", turn_limit=5, before_turn=None)
    read.reset_mock()
    await api.get_conversation_history_endpoint(8, turn_limit=5, cursor=encode_history_cursor(8, 12))
    read.assert_called_once_with(8, "owner", turn_limit=5, before_turn=12)


def test_question_directory_returns_null_cursor_on_final_page(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    read = mocker.patch.object(api, "list_conversation_questions", return_value=([{"message_id": 71}], None))

    assert api.get_conversation_questions_endpoint(8, limit=2).data == {
        "items": [{"message_id": 71}], "next_cursor": None,
    }
    read.assert_called_once_with(8, "owner", 2, None)


@pytest.mark.parametrize("endpoint,args,reader", [
    (api.get_conversation_questions_endpoint, (8,), "list_conversation_questions"),
    (api.get_conversation_question_preview_endpoint, (8, 52), "get_conversation_question_preview"),
])
def test_question_reads_require_a_valid_session(mocker, endpoint, args, reader):
    mocker.patch.object(api, "get_current_user_id", side_effect=UnauthorizedError("Invalid session"))
    read = mocker.patch.object(api, reader)

    with pytest.raises(HTTPException) as error:
        endpoint(*args, authorization="invalid")

    assert error.value.status_code == 401
    read.assert_not_called()


def test_question_preview_returns_excerpt_or_missing_target(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    read = mocker.patch.object(api, "get_conversation_question_preview", return_value="Stored reply")

    assert api.get_conversation_question_preview_endpoint(8, 52).data == {"reply_excerpt": "Stored reply"}
    read.assert_called_once_with(8, "owner", 52)
    read.side_effect = ConversationNotFoundError("Missing question")
    with pytest.raises(HTTPException) as error:
        api.get_conversation_question_preview_endpoint(8, 53)
    assert error.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [{}, {"first_user_message_id": 51, "source_message_id": 52}])
async def test_branch_passes_only_supplied_anchors_to_the_repository(mocker, target):
    mocker.patch.object(api, "get_current_user_id", return_value=("owner", "tenant"))
    branch = mocker.patch.object(conversation, "branch_conversation", return_value={"conversation_id": 9})
    request = BranchConversationRequest(conversation_id=8, turn_index=1, **target)

    assert (await api.branch_conversation_endpoint(request)).data == {"conversation_id": 9}
    branch.assert_called_once_with(8, 1, user_id="owner", **target)


@pytest.mark.parametrize("scope,boundary", [
    ({}, None),
    ({"assistant_message_id": 52}, None),
    ({"around_message_id": 51}, None),
    ({"turn_limit": 5, "before_turn": None}, 0),
    ({"turn_limit": 5, "before_turn": 4}, None),
    ({"turn_limit": 5, "before_turn": None, "after_turn": 4}, 9),
])
def test_history_service_dispatches_scope_and_preserves_cursor_contract(mocker, scope, boundary):
    read = mocker.patch.object(conversation, "get_conversation_history", return_value={
        "conversation_id": 8, "create_time": 1000, "message_records": [],
        "image_records": [], "search_records": [], "next_before_turn": boundary, "next_after_turn": boundary,
    })

    result, = conversation.get_conversation_history_service(8, "owner", **scope)

    read.assert_called_once_with(8, "owner", **scope)
    assert result["message"] == []
    if "around_message_id" in scope:
        assert result["next_cursor"] is None
        assert result["newer_cursor"] is None
    elif "after_turn" in scope:
        assert "next_cursor" not in result
        assert decode_history_cursor(8, result["newer_cursor"]) == boundary
    elif "turn_limit" not in scope:
        assert "next_cursor" not in result
        assert "newer_cursor" not in result
    elif boundary is None:
        assert result["next_cursor"] is None
    else:
        assert decode_history_cursor(8, result["next_cursor"]) == boundary


def test_run_result_route_uses_verified_owner_and_maps_not_found(mocker):
    mocker.patch.object(automation_api, "get_current_user_id", return_value=("owner", "tenant"))
    reply = {"message_id": 52, "role": "assistant", "message": "Saved reply"}
    read = mocker.patch.object(automation_api.agent_automation_facade, "get_run_result", return_value=reply)

    assert automation_api.get_run_result(9, authorization="session").data == reply
    read.assert_called_once_with(9, "tenant", "owner")
    read.side_effect = AutomationNotFoundError("Run not found")
    with pytest.raises(HTTPException) as error:
        automation_api.get_run_result(9, authorization="session")
    assert error.value.status_code == 404


def test_run_result_rejects_missing_run_before_looking_up_its_task(mocker):
    mocker.patch.object(automation.automation_execution, "get_run", return_value=None)
    task = mocker.patch.object(automation.automation_execution, "get_task")

    with pytest.raises(AutomationNotFoundError):
        automation.agent_automation_facade.get_run_result(9, "tenant", "owner")
    task.assert_not_called()


@pytest.mark.parametrize("history", [[], [{"message": []}]])
def test_run_result_is_empty_when_linked_reply_is_unavailable(mocker, history):
    mocker.patch.object(automation.automation_execution, "get_run", return_value={
        "task_id": 5, "conversation_id": 7, "assistant_message_id": 553,
    })
    mocker.patch.object(automation.automation_execution, "get_task", return_value={"conversation_id": 7})
    read = mocker.patch.object(automation, "get_conversation_history_service", return_value=history)

    assert automation.agent_automation_facade.get_run_result(9, "tenant", "owner") is None
    read.assert_called_once_with(7, "owner", assistant_message_id=553)
