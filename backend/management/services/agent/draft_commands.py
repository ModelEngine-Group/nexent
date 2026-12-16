# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate run-scoped grants and commit Agent drafts under Management ownership."""

import json
import logging
from uuid import uuid4

from nexent_agentos.creator_ingress import CreatorDraftCommand
from contracts.errors.exceptions import (
    AgentDraftEditError,
    TagManagementConflictError,
    TagManagementNotFoundError,
)
from contracts.errors.exceptions import (
    ValidationError as DomainValidationError,
)
from contracts.nl2agent_configuration import PATCH_MODELS
from nexent.core.concurrency import run_blocking
from pydantic import ValidationError
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.nl2agent_configuration_fields import ConfigurationError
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
from infrastructure.nl2agent_tool_config import NL2AGENT_RECEIPT_KEY
from infrastructure.nl2agent_tool_scope import (
    NL2AgentToolScope,
    load_nl2agent_tool_grant,
)
from infrastructure.rdb.nl2agent_configuration import (
    read_draft_configuration,
    save_draft_configuration,
)
from infrastructure.rdb.nl2agent_drafts import (
    save_creator_draft_fields,
    validate_creator_draft_completion,
)
from infrastructure.redis.nl2agent_prompt_state import require_no_pending
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError

logger = logging.getLogger(__name__)


def _resource_scope(scope: NL2AgentToolScope) -> ResourceScope:
    return ResourceScope(scope.tenant_id, scope.user_id, scope.agent_id, scope.conversation_id, scope.run_id)


def _error(code, *, retryable=False, **details) -> str:
    return json.dumps({"status": "error", "code": code, "retryable": retryable, **details}, separators=(",", ":"))


async def _draft_io(name, function, *args):
    return await run_blocking(name, function, *args, lane="control-io", owner="management")


async def _ensure_no_pending_prompt(scope: NL2AgentToolScope):
    if scope.conversation_id:
        await require_no_pending(_resource_scope(scope))


async def _save_fields(scope: NL2AgentToolScope, fields) -> str | dict:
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
        if "prompt" in validated.model_fields_set:
            if validated.model_fields_set != {"prompt"}:
                return _error("save_prompt_separately")
            if not scope.run_id or not scope.conversation_id:
                return _error("invalid_prompt_context")
            proposed = await propose_creator_prompt(_resource_scope(scope), validated.prompt)
            if proposed.get("subtype") == "prompt_generation":
                return _tool_result(json.dumps({"status": "pending_confirmation", "agent_id": scope.agent_id}), {
                    NL2AGENT_RECEIPT_KEY: {
                        "event_id": uuid4().hex, "run_id": scope.run_id,
                        "conversation_id": scope.conversation_id, "payload": proposed,
                    },
                })
            return serialize_agent_draft_save_result(SaveAgentDraftFieldsSuccess.model_validate(proposed))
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
    except AgentDraftEditError as exc:
        return failure(exc.code)
    except Exception:
        logger.exception("Management could not save NL2Agent draft fields")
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
        logger.exception("Management could not validate NL2Agent completion")
        return _error("generation_validation_failed", retryable=True)

    result = json.dumps({"status": "success", "agent_id": scope.agent_id}, separators=(",", ":"))
    state = json.dumps({"event": "agent_generation_completed", "agent_id": scope.agent_id}, separators=(",", ":"))
    return f"{result}\n<nl2a_state>{state}</nl2a_state>"


def _tool_result(content, meta):
    return {"agentos_tool_result": True, "content": [{"type": "text", "text": content}], "meta": meta}


async def _configuration_tool(scope, call):
    section = call.arguments["section"]
    reading = call.tool == "read_agent_configuration"
    args = (scope.agent_id, scope.tenant_id, scope.user_id, section)
    try:
        if not isinstance(section, str) or section not in PATCH_MODELS:
            raise ConfigurationError("invalid_configuration")
        if reading:
            values = await _draft_io("nl2agent-config-read", read_draft_configuration, *args)
            return {"status": "success", "agent_id": scope.agent_id, "section": section, "configuration": values}

        changes = call.arguments["changes"]
        if section == "advanced" and isinstance(changes, dict) and scope.policy_clarification and (
            "enable_protocol_repair_retry" in changes
        ):
            raise ConfigurationError("policy_clarification_required")
        patch = PATCH_MODELS[section].model_validate(changes).model_dump(mode="json", exclude_unset=True)
        fields = await _draft_io("nl2agent-config-update", save_draft_configuration, *args, patch)
    except AgentDraftEditError as exc:
        code = exc.code
    except ConfigurationError as exc:
        code = str(exc)
    except (ValueError, DomainValidationError, TagManagementConflictError, TagManagementNotFoundError):
        code = "invalid_configuration"
    except Exception:
        logger.exception("Management could not process NL2Agent configuration")
        code = "configuration_operation_failed"
    else:
        content = json.dumps({
            "status": "success", "agent_id": scope.agent_id, "section": section, "updated_fields": fields,
        })
        return _tool_result(content, {
            NL2AGENT_RECEIPT_KEY: {
                "event_id": uuid4().hex, "run_id": scope.run_id, "conversation_id": scope.conversation_id,
                "payload": {"event": "agent_draft_fields_saved", "agent_id": scope.agent_id, "updated_fields": fields},
            },
        })
    error = {"status": "error", "code": code, "retryable": code in {"configuration_changed", "configuration_operation_failed"}}
    if reading:
        return error
    return _tool_result(json.dumps(error), None)



async def propose_creator_prompt(scope, prompt):
    from management.services.agent.nl2agent_prompt_service import propose
    return await propose(scope, prompt)


async def execute_draft_command(call: CreatorDraftCommand, actor: ServicePrincipal):
    scope = await _draft_io("nl2agent-tool-grant", load_nl2agent_tool_grant, call, actor)
    if scope is None:
        return None
    if call.tool in {"read_agent_configuration", "save_agent_configuration"}:
        return await _configuration_tool(scope, call)
    if call.tool == "save_agent_draft_fields":
        output = await _save_fields(scope, call.arguments["fields"])
    else:
        output = await _validate_completion(scope)
    if isinstance(output, dict):
        return output
    converted = extract_nl2agent_receipt(output, scope.run_id, scope.conversation_id)
    if converted is None:
        return output
    content, meta = converted
    return _tool_result(content, meta)


async def apply_owned_prompt(scope, action, data, *, resume_confirmation=False):
    from infrastructure.rdb.nl2agent_drafts import authorize_creator_draft
    from management.services.agent.nl2agent_prompt_service import apply_action

    await run_blocking(
        "creator-prompt-authorization", authorize_creator_draft, scope.agent_id, scope.tenant_id,
        scope.user_id, lane="control-io", owner="management",
    )
    return await apply_action(scope, action, data, resume_confirmation=resume_confirmation)
