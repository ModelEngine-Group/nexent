# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate Runtime's local chat and automation model adapters."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agentos.protocol import AgentRunLookup, AgentRunReference, ChatOptions
from contracts.agent.automation import AutomationIntentContext, AutomationPromptContext
from agentos.identity import ServicePrincipal
from nexent.storage.models import OperationContext
from runtime.agentos.automation import context as automation_context, models as automation_models
from runtime.model import chat
from runtime.model.inference import ModelAccessError, ModelService


def record(model_id, *, tenant="tenant", delete_flag="N", model_type="llm"):
    return {"model_id": model_id, "tenant_id": tenant, "delete_flag": delete_flag, "model_type": model_type}


@pytest.fixture(autouse=True)
def _automation_configuration(monkeypatch):
    snapshot = SimpleNamespace(
        get=lambda key: {"AGENT_AUTOMATION_MIN_INTERVAL_SECONDS": 5}[key]
    )
    monkeypatch.setattr(
        "infrastructure.automation_intent.get_config_snapshot",
        lambda: snapshot,
    )


@pytest.mark.asyncio
async def test_local_model_chat_invokes_runtime_adapter_in_actor_scope(mocker):
    load = mocker.Mock(return_value=record(7))
    invoke = AsyncMock(return_value=SimpleNamespace(content="answer"))
    adapter = mocker.Mock(return_value=SimpleNamespace(invoke=invoke))
    service = ModelService(load, adapter)
    options = dict(
        model_id=7, system_prompt="system", user_prompt="question", user_id="actor",
        tenant_id="tenant", options=ChatOptions(temperature=0.2, top_p=0.9),
    )

    assert await chat.invoke_chat_prompt(**options, model_service=service) == "answer"
    load.assert_called_once()
    assert load.call_args.args == (7, ServicePrincipal("actor", "tenant"))
    assert isinstance(load.call_args.kwargs["context"], OperationContext)
    assert adapter.call_args.kwargs == {"stream": False, "temperature": 0.2, "top_p": 0.9}
    assert invoke.await_args.args[0].messages == [
        {"role": "system", "content": "system"}, {"role": "user", "content": "question"},
    ]
    load.return_value = record(7, tenant="other")
    with pytest.raises(ModelAccessError) as denied:
        await chat.invoke_chat_prompt(**options, model_service=service)
    assert (denied.value.status, denied.value.code) == (404, "MODEL_NOT_FOUND")
    assert invoke.await_count == 1


@pytest.mark.parametrize("bad", [None, record(7, tenant="other"), record(7, delete_flag="Y"), record(7, model_type="rerank")])
def test_automation_excludes_unauthorized_or_incompatible_model_records(mocker, bad):
    lookup = mocker.patch.object(automation_models, "get_model_by_model_id", return_value=bad)
    bound = mocker.patch.object(automation_models, "get_bound_model", return_value=record(9))
    assert automation_models.resolve_model_id(7, "tenant") == 9
    lookup.assert_called_once_with(7, "tenant")
    bound.assert_called_once_with("tenant", "llm")
    bound.return_value = record(9, tenant="other")
    assert automation_models.resolve_model_id(None, "tenant") is None


@pytest.mark.asyncio
async def test_automation_intent_uses_actor_and_keeps_rule_fallback(mocker):
    context = AutomationIntentContext(
        tenant_id="tenant", user_id="actor", model_id=8, timezone="Asia/Shanghai",
        message="每天早上八点检查服务状态", force_llm=True, reference_time=datetime(2026, 12, 3, tzinfo=timezone.utc),
    )
    choose = mocker.patch.object(automation_models, "_resolve_model", return_value=8)
    invoke = mocker.patch.object(automation_models, "invoke_chat_prompt", side_effect=TimeoutError("model timed out"))
    result = await automation_models.analyze_intent(context)
    assert result["is_automation_intent"] and result["analysis_source"] == "rule"
    choose.assert_awaited_once_with(8, "tenant")
    payload = invoke.await_args.kwargs
    assert (payload["model_id"], payload["user_id"], payload["tenant_id"]) == (8, "actor", "tenant")
    assert payload["options"].max_output_tokens == 700


@pytest.mark.asyncio
async def test_automation_intent_reads_changed_min_interval(mocker):
    values = {"AGENT_AUTOMATION_MIN_INTERVAL_SECONDS": 5}
    snapshot = SimpleNamespace(get=lambda key: values[key])
    mocker.patch(
        "infrastructure.automation_intent.get_config_snapshot",
        lambda: snapshot,
    )
    context = AutomationIntentContext(
        tenant_id="tenant",
        user_id="actor",
        model_id=8,
        timezone="Asia/Shanghai",
        message="每五分钟检查服务状态",
        force_llm=True,
        reference_time=datetime(2026, 12, 3, tzinfo=timezone.utc),
    )
    mocker.patch.object(automation_models, "_resolve_model", return_value=8)
    response = json.dumps(
        {
            "is_automation_intent": True,
            "confidence": 0.98,
            "title": "检查服务",
            "instruction": "检查服务状态",
            "schedule": {
                "rule_type": "INTERVAL",
                "timezone": "Asia/Shanghai",
                "cron_expr": None,
                "interval_seconds": 300,
                "start_at": None,
                "end_at": None,
                "max_fire_count": None,
            },
            "schedule_error": None,
        },
        ensure_ascii=False,
    )
    mocker.patch.object(
        automation_models,
        "invoke_chat_prompt",
        return_value=response,
    )

    first = await automation_models.analyze_intent(context)
    assert first["schedule_trigger"].interval_seconds == 300

    values["AGENT_AUTOMATION_MIN_INTERVAL_SECONDS"] = 600
    second = await automation_models.analyze_intent(context)
    assert second["schedule_trigger"] is None
    assert "600" in second["schedule_error"]


@pytest.mark.asyncio
async def test_automation_content_and_confirmation_use_local_model(mocker):
    mocker.patch.object(automation_models, "_resolve_model", return_value=8)
    invoke = mocker.patch.object(automation_models, "invoke_chat_prompt", side_effect=[
        '{"title":"Project summary","instruction":"Send the project summary"}',
        "<think>internal</think>CONFIRM",
    ])
    content = await automation_models.generate_task_content(AutomationPromptContext(
        tenant_id="tenant", instruction="Send the project summary", language="en",
    ), user_id="actor")
    assert content.title == "Project summary"
    decision = await automation_models.classify_reply("Yes, create it", "tenant", "actor", 8)
    assert decision == "CONFIRM"
    calls = [call.kwargs for call in invoke.await_args_list]
    assert [(call["user_id"], call["tenant_id"]) for call in calls] == [("actor", "tenant")] * 2
    assert calls[1]["options"].max_output_tokens == 64


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "cancelled", "allowed"), [
    ("running", False, True), ("running", True, False), ("completed", False, False),
])
async def test_local_automation_source_requires_owned_running_execution(mocker, status, cancelled, allowed):
    reference = AgentRunReference(conversation_id=12, run_id="a" * 32)
    actor = ServicePrincipal("actor", "tenant")
    pending = SimpleNamespace(assistant_message_id=None)
    confirmed = SimpleNamespace(reference=reference, user_id=actor.user_id, tenant_id=actor.tenant_id,
                                message_index=8, assistant_message_id=44)
    lookup = mocker.patch.object(automation_context.store, "automation_turn", return_value=pending)
    confirm = mocker.patch.object(automation_context.store, "confirm_admitted_turn", return_value=confirmed)
    source = mocker.patch.object(automation_context.store, "automation_source", return_value={
        "agent_id": 7, "source_message_id": 40, "user_message": "确认创建",
        "confirm_from_chat": True, "confirmation_action": "explicit",
    })
    inspect = mocker.patch.object(automation_context, "inspect_run", return_value=SimpleNamespace(
        run_id=reference.run_id, conversation_id=reference.conversation_id, status=status,
        cancellation_requested=cancelled,
    ))

    async def inline(_task, function, *args):
        return function(*args)

    mocker.patch.object(automation_context, "_read", side_effect=inline)
    context = await automation_context.load_automation_context(reference, actor)
    lookup.assert_called_once_with(reference, actor.user_id, actor.tenant_id)
    inspect.assert_awaited_once_with(AgentRunLookup(**reference.model_dump()), actor)
    if allowed:
        assert (context.user_message, context.source_message_id, context.confirmation_before_index) == ("确认创建", 40, 7)
        confirm.assert_called_once_with(reference, actor.user_id, actor.tenant_id)
        source.assert_called_once_with(confirmed)
    else:
        assert context is None
        confirm.assert_not_called()
        source.assert_not_called()
