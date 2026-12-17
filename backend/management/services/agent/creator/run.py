# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize and dispatch NL2Agent creation through AgentOS."""

import json
import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import aclosing
from uuid import uuid4

from anyio import CancelScope
from redis.exceptions import RedisError

from contracts.agent import NL2AgentRunRequest
from agentos.protocol import PreparedAgentCreatorRun
from infrastructure.agent_output.creator_stream import with_creator_progress
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.nl2agent_creator_card import apply_creator_card
from infrastructure.redis.nl2agent_state import ResourceScope
from infrastructure.agent_output.agentos_events import iter_sse_frames
from infrastructure.nl2agent_draft_validation import (
    Nl2AgentDraftSaveError, _parse_nl2agent_card_action_agent_id,
    _requires_policy_clarification,
)
from infrastructure.nl2agent_tool_scope import NL2AgentToolScopeUnavailable
from management.services.agent.nl2agent.callback import close_nl2agent_tool_grant, open_nl2agent_tool_grant
from infrastructure.agent_snapshot_input import build_evaluation_input
from management.services.agent.runtime.client import forward_creator_run
from management.services.conversation.creation_mode import has_agent_creation_confirmation
from management.services.model.creator_snapshot import prepare_creator_model
from nexent.core.concurrency import run_blocking
from management.services.agent.nl2agent.prompt_service import build_verified_bound_resources_context

logger = logging.getLogger(__name__)

def _creator_frames(response, payload, actor):
    scope = ResourceScope(actor.tenant_id, actor.user_id, payload.agent_id,
                          str(payload.conversation_id), payload.run_id) if payload.conversation_id is not None else None
    return with_creator_progress(iter_sse_frames(response), scope, owner="management")


async def prepare_nl2agent_snapshot(
    request: NL2AgentRunRequest, actor: ServicePrincipal, language: str,
) -> PreparedAgentCreatorRun:
    action_agent_id = _parse_nl2agent_card_action_agent_id(request.query)
    if action_agent_id is not None and request.agent_id != action_agent_id:
        raise Nl2AgentDraftSaveError("agent_context_mismatch")
    confirmed_creation = False
    if action_agent_id is None and request.conversation_id is None and request.creation_confirmation_message_id:
        confirmed_creation = await run_blocking(
            "nl2agent-confirmed-creation", has_agent_creation_confirmation,
            request.creation_confirmation_message_id, actor.user_id, actor.tenant_id,
            lane="control-io", owner="management",
        )
    model_scope = await run_blocking(
        "nl2agent-model", prepare_creator_model, request, actor.tenant_id, lane="control-io", owner="management",
    )
    context = await build_verified_bound_resources_context(
        agent_id=request.agent_id, user_id=actor.user_id, tenant_id=actor.tenant_id,
    )
    run_input = await run_blocking(
        "nl2agent-input", build_evaluation_input, request.query, request.minio_files,
        [item for item in request.history or [] if item.role in {"user", "assistant"}],
        actor.user_id, actor.tenant_id, lane="control-io", owner="management",
    )
    return PreparedAgentCreatorRun(
        mode="nl2agent", run_id=getattr(request, "_creator_run_id", None) or uuid4().hex,
        agent_id=request.agent_id, input=run_input,
        generation_stage="prepare" if confirmed_creation else None,
        bound_resources=context.content["text"], language="en" if language == "en" else "zh", **model_scope,
    )


async def _apply_card_action(payload, actor, request, *, validate_only=False, apply_prompt=None):
    from management.services.agent.authorization import require_agent_draft_edit
    from management.services.agent.nl2agent.prompt_service import apply_action
    from management.services.agent.nl2agent.resource_flow import apply_card_action

    async def authorize(scope):
        require_agent_draft_edit(agent_id=scope.agent_id, tenant_id=scope.tenant_id, user_id=scope.user_id)

    async def bound_context(scope, *, prompt_scope):
        context = await build_verified_bound_resources_context(
            agent_id=scope.agent_id, user_id=scope.user_id, tenant_id=scope.tenant_id, prompt_scope=prompt_scope,
        )
        return context.content["text"]

    return await apply_creator_card(
        payload, actor, request, authorize=authorize, apply_prompt=apply_prompt or apply_action,
        apply_resources=apply_card_action, bound_context=bound_context, validate_only=validate_only,
    )


async def create_nl2agent_stream(
    payload: PreparedAgentCreatorRun | None,
    actor: ServicePrincipal,
    *,
    request: NL2AgentRunRequest | None = None,
    initial_frames: Iterable[dict] = (),
    open_response=None,
) -> AsyncIterator[str]:
    granted = False
    try:
        if request is not None and payload is not None:
            payload, initial_frames = await _apply_card_action(payload, actor, request)
        for frame in initial_frames:
            yield "data: " + json.dumps(frame, ensure_ascii=False) + "\n\n"
        if payload is None:
            return
        with CancelScope(shield=True):
            await run_blocking(
                "nl2agent-open-tool-grant", open_nl2agent_tool_grant, payload.run_id, payload.agent_id, actor,
                _requires_policy_clarification(payload.input.query), str(payload.conversation_id or ""),
                payload.resource_pending, lane="control-io", owner="management",
            )
            granted = True
        dispatch = open_response or forward_creator_run
        response = await dispatch(payload, actor.user_id, actor.tenant_id)
        async with aclosing(_creator_frames(response, payload, actor)) as frames:
            if response.status_code != 200:
                await anext(frames, None)
                raise RuntimeError("NL2Agent execution was rejected by Runtime")
            boundary_delivered = False
            async for frame in frames:
                if frame == b"event: agentos_execution_complete\ndata: {}":
                    return
                if frame.startswith(b"event: agentos_execution_error\ndata: "):
                    if not boundary_delivered:
                        yield frame.split(b"\n", 1)[1].decode() + "\n\n"
                    return
                if frame.startswith(b"data: "):
                    kind = json.loads(frame[6:]).get("type")
                    if not boundary_delivered or kind == "run_terminal":
                        yield frame.decode() + "\n\n"
                        if kind == "nl2a":
                            boundary_delivered = True
            if not boundary_delivered:
                raise RuntimeError("NL2Agent stream ended before the Runtime terminal")
    except Exception:
        logger.exception("NL2Agent AgentOS dispatch failed")
        yield 'data: {"type":"error","content":"NL2Agent execution failed."}\n\n'
    finally:
        if granted:
            with CancelScope(shield=True):
                try:
                    await run_blocking(
                        "nl2agent-close-tool-grant", close_nl2agent_tool_grant, payload.run_id,
                        lane="control-io", owner="management",
                    )
                except (RedisError, NL2AgentToolScopeUnavailable):
                    logger.warning("NL2Agent grant revocation will expire run_id=%s", payload.run_id)
