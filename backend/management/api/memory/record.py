# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP endpoints for managing internal memory records (Phase 2).

These endpoints are intentionally restricted to manual management of
tenant/user long-term memory. Agent short-term memory writes are routed
through the in-process ``StoreMemoryTool`` -> ``MemoryService`` pipeline,
not through HTTP, to keep the agent side lightweight.

Routes:

- POST   ``/memory/records``            Create a memory record
- GET    ``/memory/records/{memory_id}`` Read a record
- GET    ``/memory/records``            List records (with filters)
- PATCH  ``/memory/records/{memory_id}`` Update a record
- DELETE ``/memory/records/{memory_id}`` Soft-delete a record
- POST   ``/memory/records/search``     Run a retrieval
- GET    ``/memory/context``            Build an agent prompt context block

All endpoints scope results by ``(tenant_id, user_id, ...)`` derived from
the auth token. Tenant isolation keys are required and cannot be supplied
by the client.
"""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Header, HTTPException, Path, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from contracts.conversation.memory import (
    CreateMemoryRequest,
    SearchMemoryRequest,
    UpdateMemoryRequest,
)
from permission.authentication.session import get_current_user_id
from management.services.memory.access import holds_tenant_memory_point
from management.services.memory.context import get_memory_context_service
from nexent.memory.length import AgentMemoryLengthError

from management.services.memory.records import (
    MemoryRecordError,
    get_memory_record_service,
)
from management.services.memory.retrieval import get_memory_retrieval_service

logger = logging.getLogger("memory_record_app")
logger.setLevel(logging.INFO)
router = APIRouter(prefix="/memory")


def _require_tenant_admin(user_id: str) -> None:
    """Reject tenant-memory creation without the mem.tenant:create grant."""
    if not holds_tenant_memory_point(user_id, "create"):
        raise HTTPException(
            status_code=HTTPStatus.FORBIDDEN,
            detail="Tenant memory creation requires the mem.tenant:create permission",
        )


def _require_memory_point(user_id: str, action: str) -> None:
    """Gate manual memory management on the mem.tenant action it performs.

    Read endpoints need ``view``; update/delete need ``edit``/``delete``. The
    page hides the controls without the grant, and the API must agree so a
    hand-built request cannot bypass the role.
    """
    point = f"mem.tenant:{action}"
    if not holds_tenant_memory_point(user_id, action):
        raise HTTPException(
            status_code=HTTPStatus.FORBIDDEN,
            detail=f"Memory management requires the {point} permission",
        )


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("/records")
def create_record(
    payload: CreateMemoryRequest,
    authorization: Optional[str] = Header(None),
):
    """Create a memory record.

    Agents should not call this endpoint for short-term memory; they go
    through ``StoreMemoryTool``. The endpoint exists for tenant/user
    manual management and for Dreaming promotion.
    """
    user_id, tenant_id = get_current_user_id(authorization)
    if payload.layer.strip().lower() in {"tenant", "user"}:
        raise HTTPException(
            status_code=HTTPStatus.GONE,
            detail="Tenant and user memory use /memory/long-term/{scope}",
        )
    service = get_memory_record_service()
    try:
        result = service.create_memory(
            tenant_id=tenant_id,
            user_id=user_id,
            content=payload.content,
            layer=payload.layer,
            memory_type=payload.memory_type,
            agent_id=payload.agent_id,
            conversation_id=payload.conversation_id,
            concept_tags=payload.concept_tags,
            idempotency_key=payload.idempotency_key,
            created_by=user_id,
            actor="system",
        )
    except AgentMemoryLengthError as exc:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except MemoryRecordError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_ACCEPTABLE, detail=str(exc))

    return JSONResponse(status_code=HTTPStatus.OK, content=result)


@router.get("/records/{memory_id}")
def read_record(
    memory_id: int = Path(..., description="Auto-incremented memory primary key."),
    authorization: Optional[str] = Header(None),
):
    user_id, tenant_id = get_current_user_id(authorization)
    _require_memory_point(user_id, "view")
    service = get_memory_record_service()
    record = service.get_memory_for_user(memory_id=memory_id, tenant_id=tenant_id, user_id=user_id)
    if record is None:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Memory record not found")
    return JSONResponse(status_code=HTTPStatus.OK, content=record)


@router.get("/records")
def list_records(
    authorization: Optional[str] = Header(None),
    layer: Optional[str] = Query(default=None),
    memory_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default="active"),
    agent_id: Optional[str] = Query(default=None),
    conversation_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    user_id, tenant_id = get_current_user_id(authorization)
    _require_memory_point(user_id, "view")
    normalized_layer = layer.strip().lower() if layer else None
    if normalized_layer in {"tenant", "user"}:
        raise HTTPException(
            status_code=HTTPStatus.GONE,
            detail="Tenant and user memory use /memory/long-term/{scope}",
        )
    service = get_memory_record_service()
    try:
        rows = service.list_memories(
            tenant_id,
            user_id=user_id,
            agent_id=agent_id,
            conversation_id=conversation_id,
            layer=normalized_layer,
            memory_type=memory_type,
            status=status,
            limit=limit,
            offset=offset,
        )
    except (OperationalError, InterfaceError, SQLAlchemyTimeoutError) as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
            detail="Failed to load memory records",
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
            detail="Failed to load memory records",
        ) from exc
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content={"items": rows, "count": len(rows)},
    )


@router.patch("/records/{memory_id}")
def update_record(
    memory_id: int = Path(..., description="Auto-incremented memory primary key."),
    payload: UpdateMemoryRequest = Body(...),
    authorization: Optional[str] = Header(None),
):
    user_id, tenant_id = get_current_user_id(authorization)
    _require_memory_point(user_id, "edit")
    update_data: Dict[str, Any] = {"updated_by": user_id}
    if payload.content is not None:
        update_data["content"] = payload.content
    if payload.status is not None:
        update_data["status"] = payload.status
    if payload.concept_tags is not None:
        update_data["concept_tags"] = payload.concept_tags

    service = get_memory_record_service()
    try:
        ok = service.update_memory(memory_id, tenant_id, update_data)
    except AgentMemoryLengthError as exc:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail="Failed to update memory record",
        )
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content={"success": True, "memory_id": memory_id},
    )


@router.delete("/records/{memory_id}")
def delete_record(
    memory_id: int = Path(..., description="Auto-incremented memory primary key."),
    authorization: Optional[str] = Header(None),
):
    user_id, tenant_id = get_current_user_id(authorization)
    _require_memory_point(user_id, "delete")
    service = get_memory_record_service()
    ok = service.soft_delete_memory(memory_id, tenant_id, updated_by=user_id)
    if not ok:
        raise HTTPException(
            status_code=HTTPStatus.BAD_REQUEST,
            detail="Failed to delete memory record",
        )
    return JSONResponse(status_code=HTTPStatus.OK, content={"success": True})


@router.post("/records/search")
async def search_records(
    payload: SearchMemoryRequest,
    authorization: Optional[str] = Header(None),
):
    """Run a memory retrieval and return ranked hits.

    Layer resolution, embedding model lookup, and query vector computation are
    all handled inside the service layer.
    """
    user_id, tenant_id = get_current_user_id(authorization)
    retrieval = get_memory_retrieval_service()
    results = await retrieval.search_memories(
        tenant_id=tenant_id,
        user_id=user_id,
        query=payload.query,
        agent_id=payload.agent_id,
        conversation_id=payload.conversation_id,
        layers=payload.layers,
        top_k=payload.top_k,
        threshold=payload.threshold,
        hybrid=payload.hybrid,
        weight_accurate=payload.weight_accurate,
    )
    return JSONResponse(
        status_code=HTTPStatus.OK,
        content={
            "items": [result.model_dump() for result in results],
            "count": len(results),
        },
    )


@router.get("/context")
async def build_context(
    authorization: Optional[str] = Header(None),
    query: Optional[str] = Query(default=None),
    agent_id: Optional[str] = Query(default=None),
    conversation_id: Optional[str] = Query(default=None),
    layers: Optional[str] = Query(default=None, description="Comma-separated layer names"),
    top_k: int = Query(default=5, ge=1, le=100),
    threshold: float = Query(default=0.65, ge=0.0, le=1.0),
):
    """Return a memory context block ready for prompt injection."""
    user_id, tenant_id = get_current_user_id(authorization)

    parsed_layers: Optional[List[str]] = None
    if layers:
        parsed_layers = [v.strip().lower() for v in layers.split(",")]

    service = get_memory_context_service()
    context = await service.build_context(
        tenant_id=tenant_id,
        user_id=user_id,
        agent_id=agent_id,
        conversation_id=conversation_id,
        query=query,
        top_k=top_k,
        threshold=threshold,
        layers=parsed_layers,
    )

    return JSONResponse(
        status_code=HTTPStatus.OK,
        content={
            "tenant_long_term": [r.model_dump() for r in context.tenant_long_term],
            "user_long_term": [r.model_dump() for r in context.user_long_term],
            "agent_short_term": [r.model_dump() for r in context.agent_short_term],
            "external": [r.model_dump() for r in context.external],
            "prompt_text": context.to_prompt_text(),
        },
    )
