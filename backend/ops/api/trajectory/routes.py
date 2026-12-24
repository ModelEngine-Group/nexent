# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bounded historical trajectory APIs; all blocking work uses managed workers."""

import asyncio
import logging
from typing import Annotated, Literal

from contracts.errors.exceptions import UnauthorizedError
from contracts.system.trajectory import CleanupRequest, CleanupScheduleRequest, RecordsQuery, StepSearchQuery
from permission.authorization.roles import is_operations_or_super_admin, is_super_admin
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from permission.authentication.session import get_current_user_context
from nexent.core.concurrency import ManagedTaskSpec
from ops.api.trajectory.upload import read_archive_form
from ops.services.trajectory.access import Actor
from ops.services.trajectory.cleanup import cleanup
from ops.services.trajectory.cleanup_schedule import read_schedule, save_schedule
from ops.services.trajectory.collection import facets, records
from ops.services.trajectory.exchange import (
    configured_limits,
    export_conversation,
    import_archive,
)
from ops.services.trajectory.primitives import CURRENT_CANCEL, QueryError
from ops.services.trajectory.dependencies import get_service
from ops.services.trajectory.saved_imports import configured_store
from ops.services.trajectory.step_search import search_steps
from pydantic import ValidationError

logger = logging.getLogger(__name__)
PRIVATE = {"Cache-Control": "private,no-store"}


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def private_handler(request):
            if not self.path.startswith(("/trajectory/", "/conversation/agent_groups")):
                return await handler(request)
            try:
                response = await handler(request)
            except RequestValidationError:
                response = JSONResponse(
                    status_code=422, content={"detail": {"code": "invalid_parameters"}}
                )
            except HTTPException as error:
                response = JSONResponse(
                    status_code=error.status_code,
                    content={"detail": error.detail},
                    headers=error.headers,
                )
            response.headers.update(PRIVATE)
            return response

        return private_handler


router = APIRouter(prefix="/trajectory", route_class=PrivateRoute)
imports_router = APIRouter(route_class=PrivateRoute)


async def dispatch(
    request,
    authorization,
    operation,
    *,
    lane="trajectory-read",
    needs_service=True,
    request_owned=False,
):
    def work(cancel_event):
        user, tenant, roles = get_current_user_context(authorization)
        if not user:
            raise QueryError("unauthenticated", 401)
        if not is_operations_or_super_admin(roles):
            raise QueryError("administrator_required", 403)
        actor = Actor(user, tenant, "SU" if is_super_admin(roles) else "OPS")
        token = CURRENT_CANCEL.set(cancel_event)
        try:
            return operation(get_service() if needs_service else None, actor)
        finally:
            CURRENT_CANCEL.reset(token)

    try:
        manager = request.app.state.thread_manager

        async def execute():
            return await manager.run(
                lane,
                ManagedTaskSpec(
                    task_name="trajectory-query", owner=__name__, pass_cancel_event=True
                ),
                work,
            )

        if request_owned:

            async def disconnected():
                while True:
                    if (await request.receive())["type"] == "http.disconnect":
                        return

            task = asyncio.create_task(execute())
            watcher = asyncio.create_task(disconnected())
            try:
                done, _ = await asyncio.wait(
                    {task, watcher}, return_when=asyncio.FIRST_COMPLETED
                )
                if task not in done:
                    task.cancel()
                result = await task
            finally:
                task.cancel()
                watcher.cancel()
                await asyncio.gather(task, watcher, return_exceptions=True)
        else:
            result = await execute()
        if isinstance(result, Response):
            result.headers.update(PRIVATE)
            return result
        return JSONResponse(
            content={"code": 0, "message": "success", "data": result}, headers=PRIVATE
        )
    except UnauthorizedError:
        return JSONResponse(
            status_code=401,
            content={"detail": {"code": "unauthenticated"}},
            headers=PRIVATE,
        )
    except QueryError as error:
        headers = {
            **PRIVATE,
            **({"Retry-After": str(error.retry_after)} if error.retry_after else {}),
        }
        return JSONResponse(
            status_code=error.status,
            content={"detail": {"code": error.code}},
            headers=headers,
        )
    except (ValueError, ValidationError):
        return JSONResponse(
            status_code=422,
            content={"detail": {"code": "invalid_parameters"}},
            headers=PRIVATE,
        )
    except HTTPException as error:
        return JSONResponse(
            status_code=error.status_code,
            content={"detail": error.detail},
            headers={**PRIVATE, **(error.headers or {})},
        )
    except Exception as error:  # noqa: BLE001 - Contain storage/DB faults at the HTTP boundary.
        from nexent.core.concurrency import ThreadCapacityExceeded, ThreadQueueTimedOut

        if isinstance(error, (ThreadCapacityExceeded, ThreadQueueTimedOut)):
            return JSONResponse(
                status_code=503,
                content={"detail": {"code": "query_busy"}},
                headers={**PRIVATE, "Retry-After": "2"},
            )
        logger.error("trajectory.query_failed exception_type=%s", type(error).__name__)
        return JSONResponse(
            status_code=503,
            content={"detail": {"code": "query_unavailable"}},
            headers={**PRIVATE, "Retry-After": "2"},
        )


@router.get("/records")
async def list_records(request: Request, authorization: str | None = Header(None)):
    def operation(service, actor):
        params = dict(request.query_params)
        for key in ("status", "model"):
            values = request.query_params.getlist(key)
            if len(values) > 1:
                params[key] = values
        params.pop("query_id", None)  # Older clients may still send this field.
        query = RecordsQuery.model_validate(params)
        if query.facet:
            return facets(
                service,
                actor,
                query.filters,
                query.facet,
                search=query.search,
                cursor=query.cursor,
                limit=query.limit,
            )
        return records(
            service,
            actor,
            query.filters,
            view=query.view,
            page=query.page,
            page_size=query.page_size,
            sort_by=query.sort_by,
            sort_order=query.sort_order,
        )

    return await dispatch(request, authorization, operation)


@router.post("/steps/search")
async def list_steps(request: Request, body: StepSearchQuery, authorization: str | None = Header(None)):
    return await dispatch(
        request, authorization, lambda service, actor: search_steps(service, actor, body), request_owned=True,
    )


@router.get("/cleanup/schedule")
async def get_cleanup_schedule(
    request: Request,
    authorization: str | None = Header(None),
    tenant_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    all_tenants: bool = False,
):
    return await dispatch(
        request,
        authorization,
        lambda service, actor: read_schedule(actor, tenant_id, all_tenants),
        needs_service=False,
    )


@router.put("/cleanup/schedule")
async def put_cleanup_schedule(
    request: Request,
    body: CleanupScheduleRequest,
    authorization: str | None = Header(None),
):
    return await dispatch(
        request,
        authorization,
        lambda service, actor: save_schedule(
            actor,
            body.enabled,
            body.retention_days,
            body.tenant_id,
            body.all_tenants,
        ),
        needs_service=False,
    )


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    request: Request,
    conversation_id: str,
    authorization: str | None = Header(None),
    tenant_id: str | None = None,
    target_user_id: str | None = None,
    cursor: Annotated[str | None, Query(max_length=8192)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    include: str | None = None,
    message_cursor: Annotated[str | None, Query(max_length=8192)] = None,
    snapshot_id: Annotated[str | None, Query(max_length=8192)] = None,
    trajectory_ids: Annotated[list[str] | None, Query(max_length=10)] = None,
):
    if include == "round_inputs":
        if cursor or message_cursor or snapshot_id or not trajectory_ids:
            raise HTTPException(status_code=422, detail={"code": "invalid_parameters"})
        return await dispatch(
            request,
            authorization,
            lambda service, actor: service.round_inputs(
                actor, conversation_id, trajectory_ids, tenant_id=tenant_id, target_user_id=target_user_id,
            ),
        )
    return await dispatch(
        request,
        authorization,
        lambda service, actor: service.conversation(
            actor,
            conversation_id,
            tenant_id=tenant_id,
            target_user_id=target_user_id,
            cursor=cursor,
            limit=limit,
            include=include,
            message_cursor=message_cursor,
            snapshot_id=snapshot_id,
        ),
    )


@router.get("/conversations/{conversation_id}/snapshot")
async def get_snapshot(
    request: Request,
    conversation_id: str,
    trajectory_id: str,
    authorization: str | None = Header(None),
    tenant_id: str | None = None,
    target_user_id: str | None = None,
    cursor: Annotated[str | None, Query(max_length=8192)] = None,
    snapshot_id: Annotated[str | None, Query(max_length=8192)] = None,
    node_id: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
):
    return await dispatch(
        request,
        authorization,
        lambda service, actor: service.snapshot(
            actor,
            conversation_id,
            trajectory_id,
            tenant_id=tenant_id,
            target_user_id=target_user_id,
            cursor=cursor,
            snapshot_id=snapshot_id,
            node_id=node_id,
            limit=limit,
        ),
    )


@router.get("/conversations/{conversation_id}/contents/{content_id}")
async def get_content(
    request: Request,
    conversation_id: str,
    content_id: str,
    authorization: str | None = Header(None),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=4, le=1048576)] = 1048576,
):
    return await dispatch(
        request,
        authorization,
        lambda service, actor: service.content(
            actor, conversation_id, content_id, offset=offset, limit=limit
        ),
    )


@router.post("/cleanup")
async def cleanup_trajectories(
    request: Request, body: CleanupRequest, authorization: str | None = Header(None)
):
    return await dispatch(
        request,
        authorization,
        lambda service, actor: cleanup(
            service, actor, body.before_days, body.cursor, body.tenant_id
        ),
        lane="trajectory-cleanup",
    )


@router.post("/conversations/{conversation_id}/export")
async def export_trajectory(
    request: Request,
    conversation_id: str,
    authorization: str | None = Header(None),
    tenant_id: str | None = None,
    target_user_id: str | None = None,
):
    def operation(service, actor):
        content = export_conversation(
            service,
            actor,
            conversation_id,
            tenant_id,
            target_user_id,
            limits=configured_limits(),
        )
        return Response(
            content,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="trajectory-{conversation_id}.zip"',
            },
        )

    return await dispatch(request, authorization, operation, request_owned=True)


@router.post("/import")
async def import_trajectory(request: Request, authorization: str | None = Header(None)):
    # Authenticate before reading or spooling user-controlled input; recheck at parsing time.
    gate = await dispatch(
        request, authorization, lambda _, actor: None, needs_service=False
    )
    if gate.status_code != 200:
        return gate
    limits = configured_limits()
    try:
        form, upload = await read_archive_form(
            request, limits.compressed_bytes, limits.seconds
        )
    except QueryError as error:
        return JSONResponse(
            status_code=error.status,
            content={"detail": {"code": error.code}},
            headers=PRIVATE,
        )
    try:
        return await dispatch(
            request,
            authorization,
            lambda _, actor: import_archive(upload.file, limits=limits),
            needs_service=False,
            request_owned=True,
        )
    finally:
        await form.close()


@imports_router.post("/imports")
async def save_import(request: Request, authorization: str | None = Header(None)):
    gate = await dispatch(
        request, authorization, lambda _, actor: None, needs_service=False
    )
    if gate.status_code != 200:
        return gate
    limits = configured_limits()
    try:
        form, upload = await read_archive_form(
            request, limits.compressed_bytes, limits.seconds
        )
    except QueryError as error:
        return JSONResponse(
            status_code=error.status,
            content={"detail": {"code": error.code}},
            headers=PRIVATE,
        )
    try:
        return await dispatch(
            request,
            authorization,
            lambda _, actor: configured_store().create(
                actor, upload.file, upload.filename
            ),
            needs_service=False,
            request_owned=True,
        )
    finally:
        await form.close()


@imports_router.get("/imports")
async def list_imports(
    request: Request,
    authorization: str | None = Header(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: Literal["filename", "imported_at"] = "imported_at",
    sort_order: Literal["asc", "desc"] = "desc",
):
    return await dispatch(
        request,
        authorization,
        lambda _, actor: configured_store().list(
            actor, page, page_size, sort_by=sort_by, sort_order=sort_order
        ),
        needs_service=False,
    )


@imports_router.get("/imports/{import_id}")
async def read_import(
    request: Request, import_id: str, authorization: str | None = Header(None)
):
    return await dispatch(
        request,
        authorization,
        lambda _, actor: configured_store().read(actor, import_id),
        needs_service=False,
        request_owned=True,
    )


@imports_router.delete("/imports/{import_id}")
async def delete_import(
    request: Request, import_id: str, authorization: str | None = Header(None)
):
    return await dispatch(
        request,
        authorization,
        lambda _, actor: configured_store().delete(actor, import_id),
        needs_service=False,
        request_owned=True,
    )


router.include_router(imports_router)
