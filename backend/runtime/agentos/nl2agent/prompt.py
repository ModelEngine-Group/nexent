# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve a Creator prompt basis from Runtime's tenant-scoped storage."""

import json
import logging
from infrastructure.agentos_client import management_client

from nexent.core.concurrency import run_blocking
from runtime.agentos.nl2agent.catalog import project_creator_catalog

from infrastructure.nl2agent_binding_facts import verified_binding_facts
from infrastructure.nl2agent_draft_validation import AGENT_DRAFT_FIELD_ORDER
from infrastructure.redis.nl2agent_prompt_workflow import (
    binding_revision,
    read_pending_prompt,
    refresh_prompt_basis,
)
from infrastructure.rdb.nl2agent_binding_records import read_creator_binding_records
from infrastructure.redis.nl2agent_state import (
    read_resource_state,
    update_resource_state,
)
logger = logging.getLogger(__name__)


def _load_generation_state(scope):
    records = read_creator_binding_records(scope.agent_id, scope.tenant_id, scope.user_id)
    catalog = project_creator_catalog(records, scope.tenant_id)
    facts = verified_binding_facts(catalog, records["tools"], records["skills"])
    draft = records["draft"]
    return {
        "type": "nl2agent_verified_state",
        "agent_id": scope.agent_id,
        "draft_fields": {
            field: draft.get(field) is True if field == "enable_protocol_repair_retry" else draft[field]
            for field in AGENT_DRAFT_FIELD_ORDER
            if field == "enable_protocol_repair_retry" or draft.get(field) is not None
        },
        "bound_resources": facts,
        "binding_revision": binding_revision(facts, records["tools"], records["skills"]),
    }


async def _generation_state(scope):
    return await run_blocking(
        "nl2agent-generation-state", _load_generation_state, scope, lane="control-io", owner="runtime",
    )


async def bound_resources_context(scope, *, record_prompt_basis=False):
    state = await _generation_state(scope)
    if record_prompt_basis:
        await refresh_prompt_basis(scope, state, read_state=read_resource_state, update_state=update_resource_state,
                                   complete_generation=True)
    state.pop("binding_revision")
    return "Verified database binding facts: " + json.dumps(state, ensure_ascii=False, separators=(",", ":"))


async def read_generation_context(scope, goal):
    state = await _generation_state(scope)
    await refresh_prompt_basis(
        scope, state, read_state=read_resource_state, update_state=update_resource_state,
        complete_generation=goal == "complete",
    )
    state.pop("binding_revision")
    pending = await read_pending_prompt(scope, read_state=read_resource_state)
    return {"status": "success", **state, **({"pending_prompt": pending} if pending else {})}


async def apply_creator_prompt_action(scope, action, data, *, resume_confirmation=False):
    """Submit confirmation to the owner of the draft."""
    from agentos.ingress.creator import CreatorPromptAction
    from contracts.errors.exceptions import AgentDraftEditError, RuntimeCoordinationUnavailableError
    from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
    from infrastructure.redis.nl2agent_state import ResourceStateError

    payload = CreatorPromptAction(
        run_id=scope.run_id, agent_id=scope.agent_id, conversation_id=int(scope.conversation_id),
        action=action, data=data, resume_confirmation=resume_confirmation,
    )
    try:
        result = await management_client().confirm_creator_prompt(payload, scope.user_id, scope.tenant_id)
    except (RuntimeServiceTimeoutError, RuntimeServiceUnavailableError) as exc:
        raise RuntimeCoordinationUnavailableError("Creator prompt confirmation is unavailable") from exc
    except RuntimeUpstreamError as exc:
        try:
            body = json.loads(exc.content)
        except ValueError as decode_error:
            raise RuntimeCoordinationUnavailableError("Creator prompt confirmation is unavailable") from decode_error
        detail = body.get("detail") if isinstance(body, dict) else None
        code = detail.get("code") if isinstance(detail, dict) else None
        if exc.status_code == 409 and isinstance(code, str):
            raise ResourceStateError(code, retryable=detail.get("retryable") is True) from exc
        if isinstance(code, str) and code in {"agent_not_found", "agent_read_only", "agent_deleted", "agent_not_draft"}:
            raise AgentDraftEditError(code) from exc
        raise RuntimeCoordinationUnavailableError("Creator prompt confirmation is unavailable") from exc
    return result.model_dump(mode="json")
