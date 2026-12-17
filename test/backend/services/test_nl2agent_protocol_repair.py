# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Target Agent protocol policy, shared by both NL2Agent creator entries."""

from infrastructure.nl2agent_draft_fields import AgentDraftFields
from infrastructure.nl2agent_draft_validation import _requires_policy_clarification
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from runtime.agentos.agent_creator_config import build_nl2agent_system_prompt
from management.services.agent.nl2agent import drafts as service
from management.services.agent.nl2agent import tools as tools
from management.services.agent.nl2agent.prompt_service import build_verified_bound_resources_context

FIELD = "enable_protocol_repair_retry"


@pytest.mark.parametrize("value", [True, False])
def test_explicit_boolean_patch_preserves_false_and_unrelated_fields(mocker, value):
    mocker.patch.object(service, "require_agent_draft_edit", return_value={"name": "test_assistant"})
    update = mocker.patch.object(service, "update_agent_draft_fields", return_value=1)
    result = service.save_agent_draft_fields_impl(42, AgentDraftFields(**{FIELD: value}), "tenant", "user")
    update.assert_called_once_with(agent_id=42, tenant_id="tenant", fields={FIELD: value})
    assert result["updated_fields"] == [FIELD]


@pytest.mark.parametrize("value", [None, "true", "false", "yes", 0, 1, [], {}])
@pytest.mark.asyncio
async def test_invalid_policy_never_authorizes_or_writes(mocker, value):
    auth = mocker.patch.object(tools, "authenticate_identity")
    update = mocker.patch.object(service, "update_agent_draft_fields")
    mocker.patch.object(tools, "_resolve_agent_context_id", return_value=42)
    result = await tools.save_agent_draft_fields(42, {FIELD: value})
    assert json.loads(result)["code"] == "invalid_agent_fields"
    assert "<nl2a_state>" not in result
    auth.assert_not_called()
    update.assert_not_called()


def test_omitted_policy_does_not_reset_existing_setting(mocker):
    mocker.patch.object(service, "require_agent_draft_edit", return_value={FIELD: True})
    update = mocker.patch.object(service, "update_agent_draft_fields", return_value=1)
    service.save_agent_draft_fields_impl(42, AgentDraftFields(description="New purpose"), "tenant", "user")
    assert update.call_args.kwargs["fields"] == {"description": "New purpose"}


@pytest.mark.parametrize("draft,expected", [({}, False), ({FIELD: False}, False), ({FIELD: True}, True)])
@pytest.mark.asyncio
async def test_verified_state_includes_effective_policy(mocker, draft, expected):
    mocker.patch.object(service, "_load_verified_nl2agent_state", new=AsyncMock(return_value=(draft, [])))
    context = await build_verified_bound_resources_context(agent_id=42, tenant_id="tenant", user_id="user")
    state = json.loads(context.content["text"].removeprefix("Verified database binding facts: "))
    assert state["draft_fields"][FIELD] is expected


@pytest.fixture
def authorized_tool(mocker):
    mocker.patch.object(tools, "_resolve_agent_context_id", return_value=42)
    mocker.patch.object(tools, "get_http_request", return_value=SimpleNamespace(headers={"Authorization": "Bearer test"}))
    mocker.patch.object(tools, "authenticate_identity", return_value=SimpleNamespace(user_id="user", tenant_id="tenant"))
    mocker.patch.object(service, "require_agent_draft_edit", return_value={"name": "test_assistant"})


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.asyncio
async def test_policy_tool_emits_save_without_generation_completion(mocker, authorized_tool, value):
    update = mocker.patch.object(service, "update_agent_draft_fields", return_value=1)
    complete = mocker.patch.object(service, "validate_agent_generation_complete_impl", new_callable=AsyncMock)
    result = await tools.save_agent_draft_fields(42, {FIELD: value})
    body, event = result.split("\n", 1)
    assert json.loads(body)["updated_fields"] == [FIELD]
    assert json.loads(event.removeprefix("<nl2a_state>").removesuffix("</nl2a_state>")) == {
        "event": "agent_draft_fields_saved", "agent_id": 42, "updated_fields": [FIELD],
    }
    assert "agent_generation_completed" not in result
    assert "prompt_generation_failed" not in result
    update.assert_called_once_with(agent_id=42, tenant_id="tenant", fields={FIELD: value})
    complete.assert_not_awaited()


@pytest.mark.parametrize("code", ["agent_not_found", "agent_read_only", "agent_context_mismatch"])
@pytest.mark.asyncio
async def test_policy_edit_permission_failures_do_not_write(mocker, authorized_tool, code):
    mocker.patch.object(service, "require_agent_draft_edit", side_effect=service.AgentDraftEditError(code))
    update = mocker.patch.object(service, "update_agent_draft_fields")
    result = await tools.save_agent_draft_fields(42, {FIELD: True})
    assert json.loads(result)["code"] == code
    assert "<nl2a_state>" not in result
    update.assert_not_called()


@pytest.mark.asyncio
async def test_policy_storage_failure_does_not_emit_success(mocker, authorized_tool):
    mocker.patch.object(service, "update_agent_draft_fields", side_effect=RuntimeError("database unavailable"))
    result = await tools.save_agent_draft_fields(42, {FIELD: False})
    assert json.loads(result)["code"] == "draft_save_failed"
    assert json.loads(result)["retryable"] is True
    assert "<nl2a_state>" not in result


@pytest.mark.parametrize("language", ["zh", "en"])
def test_bilingual_policy_prompt_preserves_scope_and_explicit_intent(language):
    prompt = build_nl2agent_system_prompt(language)
    assert FIELD in prompt
    assert "update_execution_policy" in prompt
    assert 'enable_protocol_repair_retry=True' in prompt
    assert 'requirement_clarification' in prompt
    assert ('模型服务请求重试' in prompt or 'model-service request retries' in prompt)
    assert ('保留可信草稿当前值' in prompt or 'preserve its verified draft value' in prompt)
    assert ('四个生成字段之外的其他字段都不能' not in prompt)
    assert ('any other field outside the four generated fields are not editable' not in prompt)


def test_creator_tool_schema_advertises_boolean_policy():
    config = next(tool for tool in tools.create_nl2agent_mcp_tool_configs()
                  if tool.name == tools.SAVE_AGENT_DRAFT_FIELDS_NAME)
    assert json.loads(config.inputs)["fields"][FIELD] == "bool"
    assert FIELD in config.description


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.asyncio
async def test_real_policy_tool_result_reaches_sdk_state_channel(mocker, authorized_tool, value):
    from nexent.core.utils.observer import MessageObserver, ProcessType

    mocker.patch.object(service, "update_agent_draft_fields", return_value=1)
    result = await tools.save_agent_draft_fields(42, {FIELD: value})
    observer = MessageObserver(lang="zh", enable_nl2a_wrapper=True)
    observer.add_message("nl2agent", ProcessType.EXECUTION_LOGS, result)
    events = [json.loads(item) for item in observer.get_cached_message()]
    states = [json.loads(item["content"]) for item in events if item["type"] == ProcessType.NL2A_STATE.value]
    assert states == [{"event": "agent_draft_fields_saved", "agent_id": 42, "updated_fields": [FIELD]}]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_policy_preparation_does_not_confirm_full_generation_requirements(language):
    prompt = build_nl2agent_system_prompt(language)
    assert ("策略写入只是准备动作，不构成需求确认" in prompt
            or "only a preparatory action, not confirmation of requirements" in prompt)
    assert ("完整创建仍须等待用户确认需求卡" in prompt
            or "full generation still requires the user to confirm the requirements card" in prompt)


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ambiguous_retry_is_checked_before_policy_intent(language):
    prompt = build_nl2agent_system_prompt(language)
    assert ("歧义检查优先于" in prompt or "Check ambiguity BEFORE" in prompt)
    assert ("当前值、历史任务" in prompt or "current value, past tasks" in prompt)


@pytest.mark.parametrize("query,expected", [
    ("只关闭重试，不更改其他配置。", True),
    ("Turn off retries", True),
    ("Retry generation", True),
    ("开启严格协议与重试", False),
    ("Disable protocol repair retry", False),
    ("Enable silent repair retries", False),
    ("修改欢迎语", False),
    ('{"type":"nl2agent_card_action","agent_id":42,"answers":{"retry_scope":"yes"}}', False),
])
def test_ambiguous_retry_request_is_conservative(query, expected):
    assert _requires_policy_clarification(query) is expected


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.asyncio
async def test_ambiguous_retry_cannot_write_even_if_model_guesses(mocker, authorized_tool, value):
    mocker.patch.object(tools, "get_http_request", return_value=SimpleNamespace(headers={
        "Authorization": "Bearer test", tools.NL2AGENT_POLICY_CLARIFICATION_HEADER: "true",
    }))
    update = mocker.patch.object(service, "update_agent_draft_fields")
    result = await tools.save_agent_draft_fields(42, {FIELD: value, "description": "Must stay unchanged"})
    assert json.loads(result)["code"] == "policy_clarification_required"
    assert "<nl2a_state>" not in result
    update.assert_not_called()


@pytest.mark.asyncio
async def test_ambiguous_retry_does_not_block_unrelated_patch(mocker, authorized_tool):
    mocker.patch.object(tools, "get_http_request", return_value=SimpleNamespace(headers={
        "Authorization": "Bearer test", tools.NL2AGENT_POLICY_CLARIFICATION_HEADER: "true",
    }))
    update = mocker.patch.object(service, "update_agent_draft_fields", return_value=1)
    result = await tools.save_agent_draft_fields(42, {"description": "New purpose"})
    assert json.loads(result.split("\n", 1)[0])["status"] == "success"
    assert update.call_args.kwargs["fields"] == {"description": "New purpose"}
