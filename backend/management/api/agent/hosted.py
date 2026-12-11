# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authenticated product APIs for self-service hosted Agent deployments."""

import asyncio
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Annotated

from contracts.errors.exceptions import TenantResourceLimitError
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from management.services.agent.hosted import catalog, operations
from management.services.agent.hosted.catalog import HostedError
from management.services.agent.hosted.inputs import (
    ActionInput,
    ConfigInput,
    DraftInput,
    UploadInput,
)
from management.services.agent.hosted.operations import blocking
from management.services.permission.identity.session import get_current_user_id

router = APIRouter()


def current_identity(authorization: Annotated[str | None, Header()] = None):
    return get_current_user_id(authorization)


Identity = Annotated[tuple[str, str], Depends(current_identity)]


async def hosted_error_handler(request, exc):
    return JSONResponse(status_code=exc.status, content={"detail": {"code": exc.code}})


@router.get("/tenant_config/hosted_capability")
async def capability(identity: Identity):
    return {"hosted_agents_enabled": await blocking("check-capability", catalog.capable, *identity)}


@router.post("/agent/hosted_drafts", status_code=201)
async def create_draft(data: DraftInput, identity: Identity):
    try:
        return await blocking("create-draft", catalog.create_draft, *identity, data.name, data.description)
    except TenantResourceLimitError as exc:
        raise HostedError(429, "hosted_agent_quota") from exc


@router.get("/agent/{agent_id}/hosted_config")
async def get_config(agent_id: int, identity: Identity):
    return await blocking("read-config", catalog.get_config, agent_id, *identity)


@router.put("/agent/{agent_id}/hosted_config")
async def save_config(agent_id: int, data: ConfigInput, identity: Identity):
    return await blocking("save-config", catalog.save_config, agent_id, *identity, data)


@router.post("/agent/{agent_id}/image_uploads", status_code=201)
async def reserve_upload(agent_id: int, data: UploadInput, identity: Identity):
    return await blocking("reserve-image", catalog.reserve, agent_id, *identity, data.filename, data.size_bytes)


@router.get("/agent/{agent_id}/image_uploads/{upload_id}")
async def get_upload(agent_id: int, upload_id: str, identity: Identity):
    return await blocking("read-image", catalog.get_upload, agent_id, *identity, upload_id)


@router.put("/agent/{agent_id}/image_uploads/{upload_id}/content")
async def upload_content(agent_id: int, upload_id: str, request: Request, identity: Identity):
    writer, expected_size, existing = await blocking("begin-upload", catalog.begin_upload, agent_id, *identity, upload_id)
    digest, total = hashlib.sha256(), 0
    reason = "hosted_upload_interrupted"
    try:
        with tempfile.TemporaryDirectory(prefix="nexent-hosted-") as directory:
            path = Path(directory) / "archive.tar"
            with path.open("wb") as output:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > expected_size:
                        raise HostedError(413, "hosted_upload_size_mismatch")
                    digest.update(chunk)
                    if writer and chunk:
                        await blocking("write-image-chunk", output.write, chunk)
            if total != expected_size:
                raise HostedError(422, "hosted_upload_size_mismatch")
            if existing:
                if existing != digest.hexdigest():
                    raise HostedError(409, "hosted_image_sealed")
                return await get_upload(agent_id, upload_id, identity)
            seal = asyncio.create_task(blocking("seal-image", catalog.finish_upload, agent_id, *identity, upload_id,
                                                writer, path, digest.hexdigest(), lane="hosted-image"))
            try:
                result = await asyncio.shield(seal)
            except asyncio.CancelledError:
                # Keep the temporary archive alive until the owner has finished reading it.
                await asyncio.shield(seal)
                raise
            writer = None
            return result
    except HostedError as exc:
        reason = exc.code
        raise
    finally:
        if writer:
            await asyncio.shield(blocking("release-upload", catalog.fail_upload, agent_id, identity[1], upload_id,
                                          writer, reason))


@router.post("/agent/{agent_id}/hosted_operations", status_code=202)
async def submit(agent_id: int, data: ActionInput, identity: Identity,
                 idempotency_key: Annotated[str, Header(min_length=1, max_length=128)]):
    return await blocking("submit-operation", operations.submit, agent_id, *identity, data, idempotency_key)


@router.get("/agent/{agent_id}/hosted_operations/{operation_id}")
async def operation(agent_id: int, operation_id: str, identity: Identity):
    view, _ = await blocking("read-operation", operations.lookup, agent_id, *identity, operation_id)
    return view


@router.get("/agent/{agent_id}/hosted_deployments")
async def deployments(agent_id: int, identity: Identity):
    return await blocking("list-deployments", catalog.list_deployments, agent_id, *identity)


@router.get("/agent/{agent_id}/hosted_test_runs/{test_run_id}/events")
async def test_events(agent_id: int, test_run_id: str, identity: Identity, after_seq: Annotated[int, Query(ge=0)] = 0,
                      last_event_id: Annotated[int | None, Header(ge=0)] = None):
    await blocking("authorize-test-events", operations.lookup, agent_id, *identity, test_run_id, True)

    async def events():
        cursor = max(after_seq, last_event_id or 0)
        while True:
            response = await operations.test_command(agent_id, *identity, test_run_id, "test_events", cursor)
            for event in response.get("events", []):
                seq = int(event["seq"])
                if seq <= cursor:
                    continue
                cursor = seq
                kind = "text" if event["type"] == "answer" else event["type"]
                safe = {"seq": seq, "type": kind, "content": event.get("content", "")}
                yield f"id: {seq}\ndata: {json.dumps(safe, ensure_ascii=False)}\n\n"
            if response.get("status") in {"succeeded", "failed", "stopped"}:
                state = response["status"]
                terminal = {"seq": cursor + 1, "type": "error" if state == "failed" else "terminal", "content": state}
                yield f"data: {json.dumps(terminal)}\n\n"
                break
            await asyncio.sleep(0.75)
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@router.post("/agent/{agent_id}/hosted_test_runs/{test_run_id}/stop", status_code=202)
async def stop_test(agent_id: int, test_run_id: str, identity: Identity):
    result = await operations.test_command(agent_id, *identity, test_run_id, "test_stop")
    return {"status": result["status"], "test_run_id": test_run_id}
