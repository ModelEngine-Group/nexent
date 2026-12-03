# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute Creator draft writes and final validation in the Runtime process."""

import asyncio
import json
import logging

from contracts.agentos import NL2AgentToolCall
from contracts.errors.exceptions import AgentDraftEditError
from nexent.core.concurrency import ManagedTaskSpec, run_blocking
from pydantic import ValidationError
from runtime.thread_management import runtime_thread_manager

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.nl2agent_draft_fields import (
    NL2AGENT_PROMPT_FIELDS,
    SaveAgentDraftFieldsError,
    SaveAgentDraftFieldsInput,
    SaveAgentDraftFieldsSuccess,
    serialize_agent_draft_save_result,
)
from infrastructure.nl2agent_draft_validation import (
    Nl2AgentCompletionError,
    Nl2AgentDraftSaveError,
)
from infrastructure.nl2agent_receipt import extract_nl2agent_receipt
from infrastructure.nl2agent_tool_scope import (
    NL2AgentToolScope,
    load_nl2agent_tool_grant,
)
from infrastructure.rdb.nl2agent_drafts import (
    save_creator_draft_fields,
    validate_creator_draft_completion,
)
from infrastructure.redis.nl2agent_prompt_state import require_no_pending
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError

logger = logging.getLogger(__name__)
_TIMEOUT_SECONDS = 180


def handles_draft_tool(call: NL2AgentToolCall) -> bool:
    if call.tool == "validate_agent_generation_complete":
        return True
    fields = call.arguments.get("fields")
    return call.tool == "save_agent_draft_fields" and (not isinstance(fields, dict) or "prompt" not in fields)


def _error(code, *, retryable=False, **details) -> str:
    return json.dumps({"status": "error", "code": code, "retryable": retryable, **details}, separators=(",", ":"))


async def _draft_io(name, function, *args):
    return await run_blocking(name, function, *args, lane="control-io", owner="runtime")


async def _ensure_no_pending_prompt(scope: NL2AgentToolScope):
    if scope.conversation_id:
        await require_no_pending(ResourceScope(
            scope.tenant_id, scope.user_id, scope.agent_id, scope.conversation_id, scope.run_id,
        ))


async def _save_fields(scope: NL2AgentToolScope, fields) -> str:
    attempted = list(fields) if isinstance(fields, dict) else []

    def failure(code, retryable=False, *, include_field_state=True):
        return serialize_agent_draft_save_result(
            SaveAgentDraftFieldsError(agent_id=scope.agent_id, code=code, retryable=retryable),
            attempted if include_field_state else None,
        )

    try:
        validated = SaveAgentDraftFieldsInput(agent_id=scope.agent_id, fields=fields).fields
    except ValidationError:
        return failure("invalid_agent_fields")
    if scope.resource_pending and NL2AGENT_PROMPT_FIELDS & validated.model_fields_set:
        return failure("resource_confirmation_required", include_field_state=False)
    if scope.policy_clarification and validated.enable_protocol_repair_retry is not None:
        return failure("policy_clarification_required", include_field_state=False)

    try:
        if NL2AGENT_PROMPT_FIELDS & validated.model_fields_set:
            await _ensure_no_pending_prompt(scope)
        result = await _draft_io(
            "nl2agent-save-draft-fields", save_creator_draft_fields,
            scope.agent_id, validated, scope.tenant_id, scope.user_id,
        )
        return serialize_agent_draft_save_result(SaveAgentDraftFieldsSuccess.model_validate(result))
    except ResourceStateError as exc:
        return _error(exc.code, retryable=exc.retryable)
    except Nl2AgentDraftSaveError as exc:
        return failure(exc.code, exc.retryable)
    except Exception:
        logger.exception("Runtime could not save NL2Agent draft fields")
        return failure("draft_save_failed", retryable=True)


async def _validate_completion(scope: NL2AgentToolScope) -> str:
    if scope.resource_pending:
        return _error("resource_confirmation_required")
    try:
        await _ensure_no_pending_prompt(scope)
        await _draft_io(
            "nl2agent-validate-draft-completion", validate_creator_draft_completion,
            scope.agent_id, scope.tenant_id, scope.user_id,
        )
    except ResourceStateError as exc:
        return _error(exc.code, retryable=exc.retryable)
    except AgentDraftEditError as exc:
        return _error(exc.code)
    except Nl2AgentCompletionError as exc:
        return _error(exc.code, failed_fields=exc.failed_fields)
    except Exception:
        logger.exception("Runtime could not validate NL2Agent completion")
        return _error("generation_validation_failed", retryable=True)

    result = json.dumps({"status": "success", "agent_id": scope.agent_id}, separators=(",", ":"))
    state = json.dumps({"event": "agent_generation_completed", "agent_id": scope.agent_id}, separators=(",", ":"))
    return f"{result}\n<nl2a_state>{state}</nl2a_state>"


async def execute_draft_tool(call: NL2AgentToolCall, actor: ServicePrincipal) -> dict | str | None:
    if not handles_draft_tool(call):
        raise ValueError("Unsupported local NL2Agent draft operation")
    expected = {"fields"} if call.tool == "save_agent_draft_fields" else set()
    if call.arguments.keys() != expected:
        raise ValueError("Invalid NL2Agent tool arguments")
    scope = await _draft_io("nl2agent-tool-grant", load_nl2agent_tool_grant, call, actor)
    if scope is None:
        return None
    if call.tool == "save_agent_draft_fields":
        output = await _save_fields(scope, call.arguments["fields"])
    else:
        output = await _validate_completion(scope)
    converted = extract_nl2agent_receipt(output, scope.run_id, scope.conversation_id)
    if converted is None:
        return output
    content, meta = converted
    return {"agentos_tool_result": True, "content": [{"type": "text", "text": content}], "meta": meta}


def invoke_draft_tool(call: NL2AgentToolCall, actor: ServicePrincipal) -> dict | str:
    def run():
        return asyncio.run(asyncio.wait_for(execute_draft_tool(call, actor), timeout=_TIMEOUT_SECONDS))

    try:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            result = run()
        else:
            result = runtime_thread_manager.run_sync(
                "creator-tool", ManagedTaskSpec(task_name="nl2agent-draft-tool", owner="runtime"),
                run, timeout=_TIMEOUT_SECONDS + 1,
            )
    except Exception as exc:
        raise RuntimeError("NL2Agent draft tool service is unavailable") from exc
    if result is None:
        raise RuntimeError("NL2Agent draft tool run is unavailable")
    return result
