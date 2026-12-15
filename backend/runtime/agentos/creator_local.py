# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute and project Creator snapshots without crossing a service boundary."""

import json
import logging
from contextlib import aclosing

from anyio import CancelScope
from fastapi import HTTPException
from redis.exceptions import RedisError
from starlette.responses import JSONResponse, StreamingResponse

from contracts.constants import environment
from contracts.errors.exceptions import (
    AgentDraftEditError, AgentRunAlreadyActiveError, AppException, ForbiddenError, RunModelControlsError, RuntimeCapacityExceededError,
    RuntimeCoordinationUnavailableError, RuntimeQueueTimeoutError, UnauthorizedError, WorkbenchError,
)
from infrastructure.agent_output.agentos_events import iter_sse_frames
from infrastructure.agent_output.creator_history import validate_creator_card_action
from infrastructure.agent_output.creator_stream import bind_creator_trajectory, with_creator_progress
from infrastructure.agent_output.skill_creation import project_creation_events
from infrastructure.nl2agent_draft_validation import (
    Nl2AgentDraftSaveError, _parse_nl2agent_card_action_agent_id, _requires_policy_clarification,
)
from infrastructure.nl2agent_creator_card import apply_creator_card
from infrastructure.nl2agent_resource_recommendation import Nl2AgentResourceError
from infrastructure.nl2agent_tool_scope import (
    NL2AgentToolScope, NL2AgentToolScopeUnavailable, close_nl2agent_tool_grant, open_nl2agent_tool_grant,
)
from infrastructure.rdb.creator_access import may_create_resource
from infrastructure.rdb.creator_history import read_creator_history
from infrastructure.rdb.nl2agent_drafts import authorize_creator_draft
from infrastructure.rdb.system_agent_records import find_system_creator_id
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
from nexent.core.concurrency import run_blocking
from runtime.agentos.creator_snapshot import prepare_agent_creator_snapshot, prepare_skill_creator_snapshot
from runtime.agentos.ephemeral import open_ephemeral_run
from runtime.agentos.nl2agent_prompt import apply_creator_prompt_action, bound_resources_context
from runtime.agentos.nl2agent_resource_tools import apply_resource_card

logger = logging.getLogger(__name__)
_COMPLETE = b"event: agentos_execution_complete\ndata: {}"
_ERROR = b"event: agentos_execution_error\ndata: "


async def _local_observer_frames(payload, actor):
    snapshot = bind_creator_trajectory(payload, actor.user_id, actor.tenant_id)
    response = await open_ephemeral_run(None, snapshot, actor, watch_disconnect=False)
    if response.status_code != 200:
        raise RuntimeError("Runtime rejected Creator execution")
    async with response.consume(), aclosing(iter_sse_frames(response)) as frames:
        async for frame in frames:
            yield frame


async def _skill_observer_events(payload, actor):
    async with aclosing(_local_observer_frames(payload, actor)) as frames:
        async for frame in frames:
            if frame.startswith(_ERROR):
                yield {"type": "agentos_execution_error", "payload": frame[len(_ERROR):].decode()}
                return
            if frame == _COMPLETE:
                return
            if frame.startswith(b"data: "):
                yield frame[6:].decode()
        raise RuntimeError("NL2Skill stream ended before the Runtime terminal")


def skill_creator_stream(payload, actor):
    return project_creation_events(_skill_observer_events(payload, actor), payload.target_files)


def creator_card_subtype(query):
    if _parse_nl2agent_card_action_agent_id(query) is None:
        return None
    return json.loads(query).get("subtype")


async def apply_agent_creator_card(payload, actor, request, *, validate_only=False):
    async def authorize(scope):
        await run_blocking(
            "creator-card-draft", authorize_creator_draft, scope.agent_id, scope.tenant_id, scope.user_id,
            lane="control-io", owner="runtime",
        )

    async def bound_context(scope, *, prompt_scope):
        return await bound_resources_context(prompt_scope or scope, record_prompt_basis=prompt_scope is not None)

    return await apply_creator_card(
        payload, actor, request, authorize=authorize, apply_prompt=apply_creator_prompt_action,
        apply_resources=apply_resource_card, bound_context=bound_context, validate_only=validate_only,
    )


async def agent_creator_stream(payload, actor, *, initial_frames=(), request=None):
    granted = False
    try:
        if request is not None and payload is not None:
            payload, initial_frames = await apply_agent_creator_card(payload, actor, request)
        for frame in initial_frames:
            yield "data: " + json.dumps(frame, ensure_ascii=False) + "\n\n"
        if payload is None:
            return
        grant = NL2AgentToolScope(
            payload.agent_id, actor.user_id, actor.tenant_id, _requires_policy_clarification(payload.input.query),
            payload.run_id, str(payload.conversation_id or ""), payload.resource_pending,
        )
        with CancelScope(shield=True):
            await run_blocking("nl2agent-open-tool-grant", open_nl2agent_tool_grant, grant, lane="control-io", owner="runtime")
            granted = True
        boundary_delivered = False
        scope = None
        if payload.conversation_id is not None:
            scope = ResourceScope(actor.tenant_id, actor.user_id, payload.agent_id, grant.conversation_id, payload.run_id)
        observer = with_creator_progress(_local_observer_frames(payload, actor), scope, owner="runtime")
        async with aclosing(observer) as frames:
            async for frame in frames:
                if frame == _COMPLETE:
                    return
                if frame.startswith(_ERROR):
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
        logger.exception("Runtime NL2Agent execution failed")
        yield 'data: {"type":"error","content":"NL2Agent execution failed."}\n\n'
    finally:
        if granted:
            with CancelScope(shield=True):
                try:
                    await run_blocking("nl2agent-close-tool-grant", close_nl2agent_tool_grant, payload.run_id,
                                       lane="control-io", owner="runtime")
                except (RedisError, NL2AgentToolScopeUnavailable):
                    logger.warning("NL2Agent grant revocation will expire run_id=%s", payload.run_id)


async def authorize_creator_request(request, kind, actor):
    allowed = await run_blocking(
        "creator-runtime-permission", may_create_resource, actor.user_id, actor.tenant_id, kind,
        lane="control-io", owner="runtime",
    )
    if not allowed:
        raise HTTPException(status_code=403, detail=f"Missing required permission: {kind}:create")
    if request.workbench_config is not None and not environment.ENABLE_AGENT_WORKBENCH:
        raise HTTPException(status_code=404, detail={"code": "WORKBENCH_DISABLED"})


async def open_transient_creator(request, kind, actor, language):
    """Start a request-owned Creator when there is no history to coordinate."""
    return await open_creator_response(
        request, kind, actor, lambda: _transient_response(request, kind, actor, language),
    )


async def _transient_response(request, kind, actor, language):
    if kind == "agent":
        payload = await prepare_agent_creator_snapshot(request, actor, language)
        if request.conversation_id is not None:
            system_id = await run_blocking("creator-system-id", find_system_creator_id, "nl2agent_main",
                                           lane="control-io", owner="runtime")
            history = await run_blocking(
                "creator-transient-owner", read_creator_history, request.conversation_id, actor.user_id, actor.tenant_id,
                system_id, lane="control-io", owner="runtime",
            ) if system_id is not None else None
            if history is None or (history.get("target") or {}).get("id") != payload.agent_id:
                raise PermissionError("Conversation is not an accessible creation session")
            validate_creator_card_action(history, request.query)
            if creator_card_subtype(request.query) == "prompt_generation":
                payload, frames = await apply_agent_creator_card(payload, actor, request)
                stream = agent_creator_stream(payload, actor, initial_frames=frames)
            else:
                stream = agent_creator_stream(payload, actor, request=request)
            return StreamingResponse(stream, media_type="text/event-stream")
        action = json.loads(request.query) if _parse_nl2agent_card_action_agent_id(request.query) is not None else {}
        if action.get("subtype") == "prompt_generation":
            raise ResourceStateError("prompt_card_stale")
        result = action.get("result")
        if (
            action.get("subtype") in {"installed_resource_binding", "local_mcp_recommendation",
                                      "suggested_resource_installation"}
            or isinstance(result, dict) and ("card_id" in result or "state_version" in result)
        ):
            return StreamingResponse(
                agent_creator_stream(None, actor, initial_frames=[{"type": "error", "content": "NL2Agent execution failed."}]),
                media_type="text/event-stream",
            )
        stream = agent_creator_stream(payload, actor)
    else:
        payload = await run_blocking(
            "nl2skill-snapshot", prepare_skill_creator_snapshot, request, actor, language,
            lane="control-io", owner="runtime",
        )
        stream = skill_creator_stream(payload, actor)
    return StreamingResponse(stream, media_type="text/event-stream")

async def open_creator_response(request, kind, actor, open_response):
    try:
        await authorize_creator_request(request, kind, actor)
        return await open_response()
    except (ResourceStateError, Nl2AgentResourceError) as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "retryable": exc.retryable}) from exc
    except AgentRunAlreadyActiveError as exc:
        raise HTTPException(status_code=409, detail={"code": "CREATOR_RUN_ACTIVE"}) from exc
    except (RuntimeCapacityExceededError, RuntimeQueueTimeoutError) as exc:
        return JSONResponse(
            status_code=429, content={"message": {"code": exc.code, "message": str(exc), "retryable": True}},
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )
    except (RuntimeCoordinationUnavailableError, RedisError):
        return JSONResponse(
            status_code=503, headers={"Retry-After": "1"},
            content={"code": "RUNTIME_COORDINATION_UNAVAILABLE", "message": "Runtime coordination is unavailable.",
                     "retryable": True},
        )
    except AgentDraftEditError as exc:
        status = {"agent_not_found": 404, "agent_read_only": 403, "agent_deleted": 403}.get(exc.code, 400)
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": "Agent draft cannot be reused."}) from exc
    except Nl2AgentDraftSaveError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": "Agent context is invalid."}) from exc
    except RunModelControlsError as exc:
        status = {"model_not_available": 404, "model_unavailable": 409, "model_type_invalid": 400}.get(exc.code, 422)
        raise HTTPException(status_code=status, detail={"code": exc.code}) from exc
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except WorkbenchError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    except (PermissionError, ForbiddenError) as exc:
        message = "Agent draft cannot be reused." if kind == "agent" else str(exc)
        raise HTTPException(status_code=403, detail=message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid Workbench creation session.") from exc
    except (AppException, HTTPException):
        raise
    except Exception as exc:
        logger.exception("Runtime Creator preparation failed")
        name = "NL2Agent" if kind == "agent" else "NL2Skill"
        raise HTTPException(status_code=500, detail=f"{name} run error.") from exc
