# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Project a verified Creator card action into the next local execution or SSE response."""

import json

from contracts.nl2agent_resources import ResourceCardAction
from infrastructure.nl2agent_draft_validation import _parse_nl2agent_card_action_agent_id
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError


async def apply_creator_card(
    payload, actor, request, *, authorize, apply_prompt, apply_resources, bound_context, validate_only=False,
):
    """Apply the authorized user action before dispatching the next creator run."""
    if _parse_nl2agent_card_action_agent_id(request.query) is None:
        return payload, []
    action = json.loads(request.query)
    data = action.get("result")
    scope = ResourceScope(actor.tenant_id, actor.user_id, payload.agent_id,
                          str(payload.conversation_id or ""), payload.run_id)
    await authorize(scope)
    frames = []
    resume = getattr(request, "_resume_confirmed_requirements", False)
    prompt_scope = None
    if action.get("subtype") == "prompt_generation":
        if not scope.conversation_id:
            raise ResourceStateError("prompt_card_stale")
        result = await apply_prompt(scope, action.get("action"), data, resume_confirmation=resume)
        if result["saved"]:
            frames.append({"type": "nl2a_state", "content": json.dumps({
                "event": "agent_draft_fields_saved", "agent_id": payload.agent_id, "updated_fields": ["prompt"],
            })})
        frames.append({"type": "nl2a", "content": json.dumps(result["card"], ensure_ascii=False)})
        if not result["resume"]:
            return None, frames
        payload = payload.model_copy(update={"generation_stage": "finalize"})
        query = ("The runtime has applied the exact prompt approved by the user. Do not regenerate or save prompt. "
                 "Continue the original full-generation task: save greeting_message and example_questions, "
                 "then call nl2a_validate_agent_generation_complete and report its actual result.")
    elif action.get("subtype") in {"installed_resource_binding", "local_mcp_recommendation", "suggested_resource_installation"}:
        raise ResourceStateError("resource_card_stale")
    elif isinstance(data, dict) and ("card_id" in data or "state_version" in data):
        if not scope.conversation_id:
            raise ResourceStateError("resource_state_expired")
        try:
            parsed = ResourceCardAction.model_validate(data)
        except ValueError as exc:
            raise ResourceStateError("invalid_resource_action") from exc
        result = await apply_resources(scope, action.get("subtype"), action.get("action"), parsed,
                                         resume_confirmation=resume, validate_only=validate_only)
        if validate_only:
            return payload, []
        if result.get("card") is not None:
            frames.append({"type": "nl2a", "content": json.dumps(result["card"], ensure_ascii=False)})
            return None, frames
        if result.get("purpose") == "generate":
            verification_pending = result.get("next_step") == "verify_resources"
            payload = payload.model_copy(update={
                "resource_pending": verification_pending,
                "generation_stage": "verify_resources" if verification_pending else "generate_prompt",
            })
            if not verification_pending:
                prompt_scope = scope
        query = "Continue from the resource action accepted by the runtime. Accepted resource action: " + json.dumps(result)
    else:
        return payload, frames
    context = await bound_context(scope, prompt_scope=prompt_scope)
    return payload.model_copy(update={
        "input": payload.input.model_copy(update={"query": query}), "bound_resources": context,
    }), frames
