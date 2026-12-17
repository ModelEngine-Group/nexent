# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from contracts.constants.constants import DEFAULT_ZH_TITLE
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb import conversation_state
from runtime.agentos.conversation import title as conversation_title


ACTOR = ServicePrincipal("owner", "tenant")
QUESTION = "如何 给阳台迷迭香补光"


@pytest.fixture
def title_services(monkeypatch):
    resolve = Mock(return_value={"model_id": 15})
    model = AsyncMock(return_value="<think>Draft</think> 阳台迷迭香补光")
    save = Mock()

    async def blocking(task, function, *args, lane, owner):
        return function(*args)

    monkeypatch.setattr(conversation_title, "get_bound_model", resolve)
    monkeypatch.setattr(conversation_title, "invoke_chat_prompt", model)
    monkeypatch.setattr(conversation_title, "save_first_conversation_title", save)
    monkeypatch.setattr(conversation_title, "run_blocking", blocking)
    return resolve, model, save


@pytest.mark.asyncio
async def test_title_uses_first_question_and_existing_tenant_model(title_services):
    resolve, model, save = title_services

    await conversation_title.generate_first_title(42, QUESTION, "zh", ACTOR)

    resolve.assert_called_once_with(ACTOR.tenant_id, "llm")
    model.assert_awaited_once()
    assert model.await_args.kwargs["model_id"] == 15
    assert model.await_args.kwargs["tenant_id"] == ACTOR.tenant_id
    assert model.await_args.kwargs["user_id"] == ACTOR.user_id
    assert QUESTION in model.await_args.kwargs["user_prompt"]
    save.assert_called_once_with(42, "阳台迷迭香补光", ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("model_output", ["", "新对话", TimeoutError()])
async def test_title_falls_back_without_another_model_call(title_services, model_output):
    _, model, save = title_services
    if isinstance(model_output, Exception):
        model.side_effect = model_output
    else:
        model.return_value = model_output
    question = "  " + QUESTION * 6 + "  "

    await conversation_title.generate_first_title(42, question, "zh", ACTOR)

    model.assert_awaited_once()
    save.assert_called_once_with(42, (QUESTION * 6)[:40], ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.asyncio
async def test_title_falls_back_when_no_model_is_configured(title_services):
    resolve, model, save = title_services
    resolve.return_value = None

    await conversation_title.generate_first_title(42, QUESTION, "zh", ACTOR)

    model.assert_not_awaited()
    save.assert_called_once_with(42, QUESTION, ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.asyncio
async def test_blank_title_without_a_question_does_not_write(title_services):
    _, model, save = title_services
    model.return_value = ""

    await conversation_title.generate_first_title(42, " \x00 ", "zh", ACTOR)

    save.assert_not_called()


@pytest.mark.asyncio
async def test_background_title_write_error_is_logged_without_retrying(title_services, caplog):
    _, model, save = title_services
    save.side_effect = SQLAlchemyError("private database details")

    await conversation_title.generate_first_title(42, QUESTION, "zh", ACTOR)

    model.assert_awaited_once()
    save.assert_called_once_with(42, "阳台迷迭香补光", ACTOR.user_id, ACTOR.tenant_id)
    assert "Title save failed conversation_id=42 error=SQLAlchemyError" in caplog.text
    assert "private database details" not in caplog.text


@pytest.mark.parametrize(
    ("owner", "revision", "deleted", "expected_title", "expected_revision"),
    [
        ("owner", 0, "N", "自动标题", 1),
        ("owner", 1, "N", DEFAULT_ZH_TITLE, 1),
        ("owner", 0, "Y", DEFAULT_ZH_TITLE, 0),
        ("another", 0, "N", DEFAULT_ZH_TITLE, 0),
    ],
)
def test_first_title_save_respects_revision_and_owner(
    monkeypatch, owner, revision, deleted, expected_title, expected_revision,
):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"nexent": None}})
    with engine.begin() as db:
        db.exec_driver_sql(
            "CREATE TABLE conversation_record_t (conversation_id INTEGER PRIMARY KEY, conversation_title TEXT,"
            " title_version INTEGER, created_by TEXT, updated_by TEXT, delete_flag TEXT, update_time TIMESTAMP)"
        )
        db.exec_driver_sql(
            "INSERT INTO conversation_record_t VALUES (42, ?, ?, ?, ?, ?, NULL)",
            (DEFAULT_ZH_TITLE, revision, owner, owner, deleted),
        )
    monkeypatch.setattr(conversation_state, "tenant_membership_matches", lambda *_: True)
    monkeypatch.setattr(conversation_state, "get_db_session", sessionmaker(engine).begin)
    conversation_state.save_first_conversation_title(42, "自动标题", ACTOR.user_id, ACTOR.tenant_id)
    with engine.connect() as db:
        assert db.exec_driver_sql("SELECT conversation_title, title_version FROM conversation_record_t").one() == (
            expected_title, expected_revision,
        )
    engine.dispose()
