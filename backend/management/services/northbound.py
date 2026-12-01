# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio
import hashlib
import json
import logging
import time
from contextlib import aclosing
from http import HTTPStatus
from os.path import basename
from typing import Any, Dict, List, Literal, Optional

from anyio import CancelScope
from fastapi import UploadFile
from fastapi.responses import StreamingResponse

from contracts.agent import AgentRequest
from contracts.authentication import NorthboundContext
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.constants.environment import (
    AIDP_API_KEY,
    AIDP_SERVER_URL,
    NORTHBOUND_IDEMPOTENCY_TTL_SECONDS,
    NORTHBOUND_RATE_LIMIT_ENABLED,
    NORTHBOUND_RATE_LIMIT_PER_MINUTE,
)
from contracts.errors.codes import ErrorCode, RuntimeMetadataValidationCode
from contracts.errors.exceptions import (
    AppException,
    ConversationNotFoundError,
    LimitExceededError,
    NorthboundStopInProgressError,
    RuntimeMetadataValidationError,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
    UnauthorizedError,
)
from contracts.object_tickets import InvalidObjectTicket, issue_download_url
from contracts.runtime_metadata import (
    runtime_metadata_hash,
    validate_runtime_metadata,
)
from contracts.tool import ToolParamsRequest
from management.db.conversation.repository import (
    get_conversation_list,
    get_conversation_messages,
)
from management.db.identity.token import log_token_usage
from contracts.agentos import AgentResume
from management.db.knowledge_base.repository import get_knowledge_info_by_tenant_id
from management.services.agent.management import get_agent_by_name_impl
from management.services.agent.runtime_client import (
    forward_agent_stop,
    forward_conversation_resume,
    forward_northbound_run,
)
from management.services.agent.versions import list_published_agents_impl
from management.services.conversation.service import (
    create_new_conversation,
    generate_conversation_title_service,
    get_conversation_service,
)
from management.services.conversation.service import (
    update_conversation_title as update_conversation_title_service,
)
from management.services.file.service import (
    resolve_minio_upload_folder,
    upload_to_minio,
    validate_urls_access,
)
from management.services.knowledge_base.scope import (
    AIDP_TOOL_CLASS,
    LOCAL_TOOL_CLASS,
    get_agent_knowledge_capabilities,
)
from management.services.knowledge_base.service import ElasticSearchService
from management.services.model.management import list_models_for_tenant
from management.services.model.resolver import get_model_descriptor
from management.thread_management import config_thread_manager
from nexent.core.concurrency import ManagedTaskSpec, run_blocking
from nexent.multi_modal.utils import parse_s3_url

from infrastructure.file_reads import read_attachment_size
from infrastructure.object_storage.read_access import can_read_object
from infrastructure.redis.run_state import runtime_state_service

logger = logging.getLogger("northbound_service")

_SSE_HEARTBEAT_INTERVAL_SECONDS = 30.0
_SSE_HEARTBEAT = b": keep-alive\n\n"


async def search_hybrid_for_northbound(ctx, payload):
    from management.services.knowledge_base.hybrid import search_runtime_hybrid
    from management.services.knowledge_base.names import resolve_search_index_names

    from infrastructure.agentos_identity import ServicePrincipal

    actor = ServicePrincipal(ctx.user_id, ctx.tenant_id)
    resolved = await resolve_search_index_names(payload.index_names, actor)
    return await search_runtime_hybrid(resolved, payload.query, actor,
        top_k=payload.top_k, weight_accurate=payload.weight_accurate, northbound=True)


# Runtime metadata validation reason -> northbound API error code.
# MCP header passthrough failures (Phase 1) map to their dedicated codes so
# callers can distinguish "bad reserved field" from generic metadata errors.
_RUNTIME_METADATA_ERROR_CODE_MAP = {
    RuntimeMetadataValidationCode.METADATA_TOO_LARGE: ErrorCode.CHAT_METADATA_TOO_LARGE,
    RuntimeMetadataValidationCode.MCP_HEADER_KEY_FORBIDDEN: ErrorCode.CHAT_MCP_HEADER_KEY_FORBIDDEN,
    RuntimeMetadataValidationCode.MCP_HEADER_VALUE_TOO_LARGE: ErrorCode.CHAT_MCP_HEADER_VALUE_TOO_LARGE,
    RuntimeMetadataValidationCode.MCP_HEADER_ROUTE_NOT_FOUND: ErrorCode.CHAT_MCP_HEADER_ROUTE_NOT_FOUND,
}



async def create_knowledge_base_for_northbound(*, ctx, knowledge_name, embedding_dim=None,
    embedding_model_id, ingroup_permission=None, group_ids=None, preserve_source_file=None):
    """Preserve the Northbound creation contract with the actual API-key actor."""
    from management.services.knowledge_base.creation import create_knowledge_base

    from infrastructure.agentos_identity import ServicePrincipal

    return await create_knowledge_base(knowledge_name, ServicePrincipal(ctx.user_id, ctx.tenant_id),
        embedding_dim=embedding_dim, embedding_model_id=embedding_model_id, ingroup_permission=ingroup_permission,
        group_ids=group_ids, preserve_source_file=preserve_source_file)


async def list_knowledge_indices_for_northbound(*, ctx, pattern='*'):
    """Preserve the public northbound list while using the authorized catalog."""
    from management.services.knowledge_base.inventory import list_knowledge_indices

    from infrastructure.agentos_identity import ServicePrincipal

    return await list_knowledge_indices(ServicePrincipal(ctx.user_id, ctx.tenant_id), ctx.tenant_id,
                                        pattern=pattern, include_stats=True)


async def list_knowledge_files_for_northbound(*, ctx, index_name):
    """Keep the northbound file contract while supplying the current actor."""
    from management.services.knowledge_base.file_listing import list_knowledge_files

    from infrastructure.agentos_identity import ServicePrincipal

    return await list_knowledge_files(index_name, ServicePrincipal(ctx.user_id, ctx.tenant_id))


async def list_knowledge_chunks_for_northbound(*, ctx, index_name, page=None, page_size=None, path_or_url=None):
    """Keep Northbound chunk responses while signing AgentOS calls as the actual user."""
    from management.services.knowledge_base.chunk_browser import KnowledgeChunkBrowser

    from infrastructure.agentos_identity import ServicePrincipal

    return await KnowledgeChunkBrowser().browse(index_name, ServicePrincipal(ctx.user_id, ctx.tenant_id),
        page=page, page_size=page_size, path_or_url=path_or_url)


async def delete_knowledge_document_for_northbound(*, ctx, index_name, path_or_url, scope):
    """Preserve Northbound's public response while using the standard deletion owner."""
    from management.services.knowledge_base.deletion_public import with_cleanup_summary

    result = await ElasticSearchService.delete_document_by_scope(
        index_name, path_or_url, scope, requested_by=ctx.user_id, tenant_id=ctx.tenant_id,
    )
    return with_cleanup_summary(result) if scope == 'full' else result


async def delete_knowledge_base_for_northbound(*, ctx, index_name):
    """Keep the public Northbound result while passing the actual actor scope."""
    return await ElasticSearchService.delete_knowledge_base(
        index_name, requested_by=ctx.user_id, tenant_id=ctx.tenant_id,
    )


async def process_uploaded_knowledge_for_northbound(*, ctx, index_name, upload_result):
    """Adapt standard ingestion to the existing northbound upload response contract."""
    from management.services.knowledge_base.ingestion import submit_knowledge_files

    from infrastructure.agentos_identity import ServicePrincipal

    _, paths, names = upload_result
    identities = {row["object_name"]: row.get("file_id") for row in getattr(upload_result, "file_records", [])}
    files = [{"path_or_url": path, "filename": name, "file_id": identities.get(path)}
             for path, name in zip(paths, names)]
    result = await submit_knowledge_files(files, index_name, ServicePrincipal(ctx.user_id, ctx.tenant_id),
                                          destination="minio", chunking_strategy="basic")
    if len(paths) == 1:
        if result and result.get("task_id"):
            return {"task_id": result["task_id"]}
        failures = (result or {}).get("results") or [{}]
        return {"status": "error", "code": "INTERNAL_ERROR", "error_code": failures[0].get("error_code"),
                "message": "Data process service failed"}
    if result is None:
        return None
    # Northbound upload has never exposed lifecycle file IDs in its batch task results.
    projected = []
    for row, submitted in zip(result["results"], files):
        item = {"file_id": None, "source": submitted["path_or_url"], "original_filename": submitted["filename"], "status": row["status"]}
        if row["status"] == "SUBMITTED":
            item["task_id"] = row["task_id"]
        else:
            item.update(error_code=row["error_code"], error_message=row.get("error_message"))
        projected.append(item)
    return {"status": result["status"], "task_ids": result["task_ids"], "results": projected,
            "submitted_count": result["submitted_count"], "failed_count": result["failed_count"]}


def _build_northbound_file_descriptor(
    upload_result: Dict[str, Any],
    original_file_name: str = "",
    file_type: Optional[str] = None,
    file_size: Optional[int] = None,
) -> Dict[str, Any]:
    """Normalize upload metadata for northbound API consumers."""
    object_name = str(upload_result.get("object_name") or "").strip()
    # Use original filename if provided, otherwise fall back to upload result or object name
    if original_file_name:
        file_name = original_file_name
    else:
        file_name = str(upload_result.get("file_name") or basename(object_name) or "")
    # Frontend-compatible field order
    descriptor = {
        "object_name": object_name,
        "name": file_name,
        "type": file_type or "file",
        # Use provided file_size, or from upload_result, or 0 as fallback
        "size": file_size if file_size is not None else upload_result.get("file_size", 0),
        # Use relative URL format matching frontend: /nexent/{object_name}
        "url": f"/nexent/{object_name}",
        "description": "",
    }
    presigned_url = upload_result.get("presigned_url")
    if presigned_url:
        descriptor["presigned_url"] = presigned_url
    return descriptor


async def upload_files_for_northbound(
    ctx: NorthboundContext,
    files: List[UploadFile],
    folder: str = "attachments",
) -> Dict[str, Any]:
    """Upload files for northbound callers and return reusable storage references."""
    if not files:
        raise ValueError("No files in the request")

    actual_folder = resolve_minio_upload_folder(folder, ctx.user_id, ctx.tenant_id)
    results = await upload_to_minio(files=files, folder=actual_folder)
    normalized_files = []
    for result, upload_file in zip(results, files):
        if result.get("success") and result.get("object_name"):
            content_type = result.get("content_type", "")
            file_type = "image" if content_type.startswith("image/") else "file"
            # Extract original filename - use upload result first, then fallback to UploadFile
            # The upload result contains the original filename passed to upload_fileobj
            original_file_name = result.get("original_file_name") or upload_file.filename or ""
            file_size = result.get("file_size", 0)
            # If file_size is 0 but we have the UploadFile, try to get size from headers
            if file_size == 0 and hasattr(upload_file, 'size') and upload_file.size:
                file_size = upload_file.size
            descriptor = _build_northbound_file_descriptor(
                result,
                original_file_name=original_file_name,
                file_type=file_type,
                file_size=file_size,
            )
            normalized_files.append(descriptor)

    if not normalized_files:
        raise ValueError("No valid files uploaded")

    success_count = sum(1 for result in results if result.get("success", False))
    failed_count = sum(1 for result in results if not result.get("success", False))

    return {
        "message": f"Processed {len(results)} files",
        "requestId": ctx.request_id,
        "summary": {
            "total": len(results),
            "uploaded": success_count,
            "failed": failed_count,
        },
        "files": normalized_files,
    }


def _normalize_northbound_attachments(
    attachments: Optional[List[Any]],
    user_id: str,
    tenant_id: str,
) -> Optional[List[Dict[str, Any]]]:
    """Convert northbound attachment references into internal minio_files objects.

    Supports two formats:
    1. List of S3 URL strings (backward compatible): ["s3://nexent/...", "/nexent/...", "attachments/..."]
    2. List of attachment objects (full metadata): [{"object_name": "...", "name": "...", ...}]
    """
    if attachments is None:
        return None
    if not isinstance(attachments, list):
        raise ValueError("attachments must be an array")

    normalized_files: List[Dict[str, Any]] = []
    for attachment in attachments:
        # Handle dict format (full attachment object)
        if isinstance(attachment, dict):
            # Use the attachment dict directly, just ensure required fields
            normalized_file = {
                "object_name": attachment.get("object_name", ""),
                "name": attachment.get("name", basename(attachment.get("object_name", ""))),
                "type": attachment.get("type", "file"),
                "size": attachment.get("size", 0),
                "url": attachment.get("url", ""),
                "description": attachment.get("description", ""),
            }
            # Add presigned_url if available, or generate one if we have object_name
            if "presigned_url" in attachment:
                normalized_file["presigned_url"] = attachment["presigned_url"]
            elif isinstance(normalized_file["object_name"], str) and can_read_object(
                normalized_file["object_name"], user_id, tenant_id,
            ):
                try:
                    normalized_file["presigned_url"] = issue_download_url(normalized_file["object_name"])
                except InvalidObjectTicket:
                    pass
            normalized_files.append(normalized_file)
            continue

        # Handle string format (S3 URL)
        if not isinstance(attachment, str) or not attachment.strip():
            raise ValueError("attachments must contain non-empty S3 URLs or object paths")

        attachment_url = attachment.strip()

        # Support multiple URL formats:
        # 1. s3://nexent/attachments/xxx.md
        # 2. /nexent/attachments/xxx.md
        # 3. attachments/xxx.md (relative path)
        if attachment_url.startswith("s3://"):
            try:
                _, object_name = parse_s3_url(attachment_url)
            except ValueError as exc:
                raise ValueError(f"Invalid S3 URL format: {attachment_url}") from exc
            validate_url = attachment_url
        elif attachment_url.startswith("/nexent/"):
            object_name = attachment_url[len("/nexent/"):]
            validate_url = f"s3://nexent/{object_name}"
        elif attachment_url.startswith("attachments/") or attachment_url.startswith("nexent/"):
            object_name = attachment_url if attachment_url.startswith("nexent/") else attachment_url
            validate_url = f"s3://nexent/{object_name}"
        else:
            raise ValueError(f"Invalid attachment format: {attachment_url}. Expected s3:// URL, /nexent/ path, or attachments/ path")

        try:
            validate_urls_access([validate_url], user_id, tenant_id)
        except PermissionError as exc:
            detail = str(exc)
            if "Invalid S3 URL format" in detail:
                raise ValueError(detail) from exc
            raise PermissionError(detail) from exc

        # Get file size from MinIO
        try:
            file_size = read_attachment_size(object_name)
        except Exception:
            file_size = 0

        # Build frontend-compatible minio_files format
        file_name = basename(object_name.rstrip("/"))
        normalized_file = {
            "object_name": object_name,
            "name": file_name,
            "type": "file",
            "size": file_size,
            # Use relative URL format matching frontend: /nexent/{object_name}
            "url": f"/nexent/{object_name}",
            "description": "",
        }
        try:
            normalized_file["presigned_url"] = issue_download_url(object_name)
        except InvalidObjectTicket:
            pass
        normalized_files.append(normalized_file)

    return normalized_files


# -----------------------------
# In-memory idempotency placeholders
# -----------------------------
# The per-tenant rate limiter moved to the shared Web layer
# (``backend/http/server/northbound.py``) so the ops ``/nb`` mirror consumes
# the same budget; re-exported below for the existing call sites.
_IDEMPOTENCY_RUNNING: Dict[str, float] = {}
_IDEMPOTENCY_LOCK = asyncio.Lock()


def _now_seconds() -> float:
    return time.time()


async def idempotency_start(key: str, ttl_seconds: Optional[int] = None) -> None:
    ttl = ttl_seconds or NORTHBOUND_IDEMPOTENCY_TTL_SECONDS
    if runtime_state_service.enabled:
        try:
            acquired = await runtime_state_service.acquire_idempotency_async(key, ttl)
        except Exception:
            logger.exception("Northbound idempotency Redis operation failed")
            raise LimitExceededError("Idempotency service is unavailable. Please try again later.")
        if not acquired:
            raise LimitExceededError("Duplicate request is still running, please wait.")
        return

    async with _IDEMPOTENCY_LOCK:
        # purge expired
        now = _now_seconds()
        expired = [k for k, v in _IDEMPOTENCY_RUNNING.items() if now - v > ttl]
        for k in expired:
            _IDEMPOTENCY_RUNNING.pop(k, None)
        if key in _IDEMPOTENCY_RUNNING:
            raise LimitExceededError("Duplicate request is still running, please wait.")
        _IDEMPOTENCY_RUNNING[key] = now


async def idempotency_end(key: str) -> None:
    if runtime_state_service.enabled:
        try:
            await runtime_state_service.release_idempotency_async(key)
        except Exception as exc:
            logger.warning("Northbound idempotency release failed: %s", exc)
        return

    async with _IDEMPOTENCY_LOCK:
        _IDEMPOTENCY_RUNNING.pop(key, None)


async def _release_idempotency_after_delay(key: str, seconds: int = 3) -> None:
    await asyncio.sleep(seconds)
    await idempotency_end(key)


# The rate limiter core lives in the shared Web layer (backend/http/server/
# northbound.py); the ops /nb mirror calls it with the shared defaults. This
# module keeps a thin call that feeds the core with its own long-standing
# patchable state — the module-level runtime_state_service and rate
# constants — so this service's callers and tests keep the exact surface
# they had before the core moved. The in-memory state objects are the shared
# singletons: clearing them here resets the shared core too.
from backend.http.server.northbound import (  # noqa: F401 - shared singletons
    _RATE_LOCK,
    _RATE_STATE,
    _minute_bucket,
)
from backend.http.server.northbound import (
    check_and_consume_rate_limit as _shared_check_and_consume_rate_limit,
)


async def check_and_consume_rate_limit(tenant_id: str) -> None:
    """Consume one request from the tenant's per-minute budget (shared core)."""
    await _shared_check_and_consume_rate_limit(
        tenant_id,
        runtime_state_service=runtime_state_service,
        enabled=NORTHBOUND_RATE_LIMIT_ENABLED,
        limit_per_minute=NORTHBOUND_RATE_LIMIT_PER_MINUTE,
    )


def _build_idempotency_key(*parts: Any) -> str:
    """Compose a generic idempotency key from arbitrary parts.

    Long text components (\u003e64 chars) are replaced with their SHA256 hash to avoid extremely long keys.
    """
    processed = []
    for p in parts:
        s = "" if p is None else str(p)
        # Hash very long segments to keep key length reasonable
        if len(s) > 64:
            s = hashlib.sha256(s.encode("utf-8")).hexdigest()
        processed.append(s)
    return ":".join(processed)


def _build_title_update_idempotency_key(tenant_id: str, conversation_id: int, title: str) -> str:
    """Build an ASCII-safe idempotency key for title updates."""
    title_hash = hashlib.sha256(title.encode("utf-8")).hexdigest()
    return _build_idempotency_key(tenant_id, str(conversation_id), title_hash)


# -----------------------------
# Agent resolver
# -----------------------------


async def _with_sse_heartbeat(source):
    """Send SSE comments while waiting for complete public event chunks."""
    events = aiter(source)
    pending = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(anext(events))
            # A timeout leaves the same upstream read pending.
            await asyncio.wait((pending,), timeout=_SSE_HEARTBEAT_INTERVAL_SECONDS)
            if not pending.done():
                yield _SSE_HEARTBEAT
                continue
            chunk = pending.result()
            pending = None
            yield chunk
    except StopAsyncIteration:
        return
    finally:
        with CancelScope(shield=True):
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            close = getattr(events, "aclose", None)
            if close is not None:
                await close()


def _finish_chat_response(response: StreamingResponse, request_id: str, conversation_id: int) -> StreamingResponse:
    response.headers["X-Request-Id"] = request_id
    response.headers["conversation_id"] = str(conversation_id)
    response.headers["X-Accel-Buffering"] = "no"
    media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if response.status_code == HTTPStatus.OK and media_type == "text/event-stream":
        del response.headers["content-length"]
        response.body_iterator = _with_sse_heartbeat(response.body_iterator)
    return response


async def start_streaming_chat(
    ctx: NorthboundContext,
    conversation_id: Optional[int],
    agent_name: str,
    query: str,
    attachments: Optional[List[Any]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    meta_data: Optional[Dict[str, Any]] = None,
    tool_params: Optional[ToolParamsRequest] = None,
    model_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    final_answer_mode: Literal["complete", "delta"] = "complete",
    stream_cursor: bool = False,
) -> StreamingResponse:
    new_conversation_data: Optional[Dict[str, Any]] = None
    try:
        if metadata is not None:
            try:
                validate_runtime_metadata(metadata)
            except RuntimeMetadataValidationError as exc:
                error_code = _RUNTIME_METADATA_ERROR_CODE_MAP.get(
                    exc.code, ErrorCode.CHAT_METADATA_INVALID
                )
                raise AppException(
                    error_code,
                    details={"reason": exc.code.value},
                ) from exc
        # Simple rate limit
        await check_and_consume_rate_limit(ctx.tenant_id)

        agent_info = get_agent_by_name_impl(agent_name=agent_name, tenant_id=ctx.tenant_id)
        agent_id = agent_info["agent_id"]
        latest_version_no = agent_info["latest_version_no"]
        if conversation_id is None:
            logging.info("No conversation_id provided, creating a new conversation")
            new_conversation_data = create_new_conversation(
                title="New Conversation",
                user_id=ctx.user_id,
                agent_id=agent_id,
            )
            conversation_id = new_conversation_data["conversation_id"]
            logging.info(f"Created new conversation with id: {conversation_id}")

        internal_conversation_id = conversation_id

        # Authorize before reading history or persisting the incoming message.
        if get_conversation_service(conversation_id, ctx.user_id, ctx.tenant_id) is None:
            raise PermissionError("Conversation is not accessible to the current identity")

        # Get history according to internal_conversation_id
        history_resp = await get_conversation_history_internal(ctx, internal_conversation_id)
        normalized_attachments = None
        if attachments is not None:
            normalized_attachments = await run_blocking(
                "northbound-attachments", _normalize_northbound_attachments,
                attachments=attachments, user_id=ctx.user_id, tenant_id=ctx.tenant_id,
                lane="control-io", owner="management.northbound",
            )
        # Idempotency: only prevent concurrent duplicate starts
        metadata_key = "inherit" if metadata is None else runtime_metadata_hash(metadata)
        composed_key = idempotency_key or _build_idempotency_key(
            ctx.tenant_id,
            str(conversation_id),
            agent_id,
            query,
            metadata_key,
        )
        agent_request = AgentRequest(
            conversation_id=internal_conversation_id,
            agent_id=agent_id,
            query=query,
            history=(history_resp.get("data", {})).get("history", []),
            minio_files=normalized_attachments,
            is_debug=False,
            tool_params=tool_params,
            model_id=model_id,
            version_no=latest_version_no,
            metadata=metadata,
            enable_automation_tool=False,
            stream_cursor=stream_cursor,
        )
        agent_request.__dict__["_runtime_metadata_entrypoint"] = "northbound"
        await idempotency_start(composed_key)
    except LimitExceededError as exc:
        raise LimitExceededError(str(exc))
    except UnauthorizedError:
        raise UnauthorizedError("Cannot authenticate.")
    except (AppException, PermissionError):
        raise
    except Exception as exc:
        raise Exception(f"Failed to start streaming chat for conversation_id {conversation_id}: {exc}") from exc

    try:
        response = await forward_northbound_run(
            agent_request, ctx.user_id, ctx.tenant_id, final_answer_mode=final_answer_mode,
        )
    finally:
        if composed_key:
            asyncio.create_task(_release_idempotency_after_delay(composed_key))

    # Preserve request metadata for conversation continuation and usage auditing.
    if ctx.token_id > 0:
        try:
            log_token_usage(
                token_id=ctx.token_id,
                call_function_name="run_chat",
                related_id=conversation_id,
                created_by=ctx.user_id,
                metadata=meta_data,
            )
        except Exception as e:
            logger.warning(f"Failed to log token usage: {str(e)}")

    if new_conversation_data is not None and response.status_code < 400:
        original_body_iterator = response.body_iterator

        async def body_iterator_with_conversation_created():
            yield ("data: " + json.dumps({"type": "conversation_created", "content": {"conversation_id": conversation_id}}, ensure_ascii=False) + "\n\n").encode("utf-8")
            async with aclosing(original_body_iterator) as events:
                async for chunk in events:
                    yield chunk

        response.body_iterator = body_iterator_with_conversation_created()

    return _finish_chat_response(response, ctx.request_id, conversation_id)


async def resume_streaming_chat(ctx: NorthboundContext, conversation_id: int | None, replay_cursor: str):
    if conversation_id is None or conversation_id <= 0:
        raise ValueError("Replay requires an existing conversation ID")
    cursor = AgentResume(
        conversation_id=conversation_id, run_id=replay_cursor.partition(":")[0], after_event_id=replay_cursor,
    )
    await check_and_consume_rate_limit(ctx.tenant_id)
    response = await forward_conversation_resume(cursor, ctx.user_id, ctx.tenant_id)
    return _finish_chat_response(response, ctx.request_id, conversation_id)


async def stop_chat(ctx: NorthboundContext, conversation_id: int, meta_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    try:
        stop_result = await forward_agent_stop(
            conversation_id=conversation_id,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
        )

        if ctx.token_id > 0:
            try:
                log_token_usage(
                    token_id=ctx.token_id,
                    call_function_name="stop_chat_stream",
                    related_id=conversation_id,
                    created_by=ctx.user_id,
                    metadata=meta_data,
                )
            except Exception as e:
                logger.warning(f"Failed to log token usage: {str(e)}")

        return {"message": stop_result.get("message", "success"), "data": conversation_id, "requestId": ctx.request_id}
    except (
        NorthboundStopInProgressError,
        RuntimeServiceTimeoutError,
        RuntimeServiceUnavailableError,
        RuntimeUpstreamError,
    ):
        raise
    except Exception as e:
        raise Exception(f"Failed to stop chat for conversation_id {conversation_id}: {str(e)}")


async def list_conversations(ctx: NorthboundContext) -> Dict[str, Any]:
    conversations = get_conversation_list(ctx.user_id)

    # Now return internal conversation_id directly
    return {"message": "success", "data": conversations, "requestId": ctx.request_id}


async def list_configured_models(ctx: NorthboundContext) -> Dict[str, Any]:
    """List the models configured for the authenticated tenant."""
    models = await list_models_for_tenant(ctx.tenant_id)
    return {"message": "success", "data": models, "requestId": ctx.request_id}


async def get_conversation_history_internal(ctx: NorthboundContext, conversation_id: int) -> Dict[str, Any]:
    """Internal helper to get conversation history without logging."""
    conversation = get_conversation_service(conversation_id, ctx.user_id, ctx.tenant_id)
    history = get_conversation_messages(conversation_id) if conversation is not None else []
    result = []
    for message in history:
        # Parse minio_files from database (stored as JSON string)
        minio_files = []
        raw_minio_files = message.get("minio_files")
        if raw_minio_files:
            try:
                minio_files = json.loads(raw_minio_files) if isinstance(raw_minio_files, str) else raw_minio_files
            except (json.JSONDecodeError, TypeError):
                logger.warning(
                    "Failed to parse minio_files for message %s",
                    message.get("message_id"),
                )
        result.append({
            "role": message["message_role"],
            "content": message["message_content"],
            "minio_files": minio_files,
        })

    response = {
        "conversation_id": conversation_id,
        "history": result
    }
    return {"message": "success", "data": response, "requestId": ctx.request_id}


async def get_conversation_history(ctx: NorthboundContext, conversation_id: int) -> Dict[str, Any]:
    try:
        return await get_conversation_history_internal(ctx, conversation_id)
    except Exception as e:
        raise Exception(f"Failed to get conversation history for conversation_id {conversation_id}: {str(e)}")


async def _get_visible_published_agents(ctx: NorthboundContext) -> list[dict]:
    """Return published agents visible to the northbound caller."""
    agent_info_list = [
        dict(agent)
        for agent in await list_published_agents_impl(
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
        )
    ]
    for agent in agent_info_list:
        agent["_northbound_tenant_id"] = ctx.tenant_id
    if ctx.tenant_id != ASSET_OWNER_TENANT_ID:
        asset_owner_agents = [
            dict(agent)
            for agent in await list_published_agents_impl(
                tenant_id=ASSET_OWNER_TENANT_ID,
                user_id=ctx.user_id,
            )
        ]
        for agent in asset_owner_agents:
            agent["_northbound_tenant_id"] = ASSET_OWNER_TENANT_ID
        agent_info_list.extend(asset_owner_agents)
    return agent_info_list


async def get_agent_info_list(ctx: NorthboundContext) -> Dict[str, Any]:
    try:
        agent_info_list = await _get_visible_published_agents(ctx)
        for agent_info in agent_info_list:
            agent_info.pop("agent_id", None)
            agent_info.pop("_northbound_tenant_id", None)

        return {"message": "success", "data": agent_info_list, "requestId": ctx.request_id}
    except Exception as e:
        raise Exception(f"Failed to get agent info list for tenant {ctx.tenant_id}: {str(e)}")


async def get_agent_info_by_name_for_northbound(
    ctx: NorthboundContext,
    agent_name: str,
) -> Dict[str, Any]:
    """Return one visible published agent selected by its exact agent name."""
    if not agent_name.strip():
        raise ValueError("agent_name is required")

    try:
        agent_info_list = await _get_visible_published_agents(ctx)
        agent_info = next(
            (
                item for item in agent_info_list
                if item.get("name") == agent_name
            ),
            None,
        )
        if agent_info is None:
            raise LookupError(f"Published agent not found: {agent_name}")

        result = dict(agent_info)
        result.pop("agent_id", None)
        result.pop("_northbound_tenant_id", None)
        return {"message": "success", "data": result, "requestId": ctx.request_id}
    except (ValueError, LookupError):
        raise
    except Exception as e:
        raise Exception(
            f"Failed to get agent info for agent_name {agent_name} in tenant {ctx.tenant_id}: {str(e)}"
        )


async def get_agent_knowledge_bases_for_northbound(
    ctx: NorthboundContext,
    agent_name: str,
) -> Dict[str, Any]:
    """Return knowledge bases the caller may pass to the selected agent tool."""
    if not agent_name.strip():
        raise ValueError("agent_name is required")

    visible_agents = await _get_visible_published_agents(ctx)
    agent = next(
        (item for item in visible_agents if item.get("name") == agent_name),
        None,
    )
    if agent is None:
        raise LookupError(f"Published agent not found: {agent_name}")

    agent_tenant_id = str(agent.get("_northbound_tenant_id") or ctx.tenant_id)
    agent_id = int(agent["agent_id"])
    version_no = agent.get("current_version_no")
    capabilities = get_agent_knowledge_capabilities(
        agent_id=agent_id,
        tenant_id=agent_tenant_id,
        version_no=int(version_no) if version_no is not None else None,
        user_id=ctx.user_id,
    )
    local_enabled = bool(capabilities["sources"]["local"]["enabled"])
    aidp_enabled = bool(capabilities["sources"]["aidp"]["enabled"])
    if local_enabled and aidp_enabled:
        raise ValueError(
            "The agent enables both local and AIDP knowledge retrieval."
        )

    if not local_enabled and not aidp_enabled:
        return {
            "message": "success",
            "data": {
                "agent_name": agent_name,
                "source": None,
                "tool_name": None,
                "range_parameter": None,
                "max_select": 0,
                "default_selected_ids": [],
                "knowledge_bases": [],
            },
            "requestId": ctx.request_id,
        }

    if local_enabled:
        records = get_knowledge_info_by_tenant_id(agent_tenant_id)
        candidate_indices = [
            str(record["index_name"])
            for record in records
            if record.get("index_name")
            and record.get("knowledge_sources") != "datamate"
        ]
        accessible_indices = set(
            ElasticSearchService.filter_accessible_indices(
                candidate_indices,
                user_id=ctx.user_id,
                tenant_id=agent_tenant_id,
            )
        )
        items = [
            {
                "id": str(record["index_name"]),
                "knowledge_id": str(record["knowledge_id"]),
                "name": str(record.get("knowledge_name") or record["index_name"]),
                "embedding_model": str(record.get("embedding_model_name") or ""),
                "embedding_model_id": record.get("embedding_model_id"),
                "is_multimodal": get_model_descriptor(
                    record.get("embedding_model_id"), agent_tenant_id
                ).is_multimodal,
            }
            for record in records
            if str(record.get("index_name") or "") in accessible_indices
        ]
        source = "local"
        tool_name = LOCAL_TOOL_CLASS
        range_parameter = "index_names"
    else:
        from ext_components.aidp.services.aidp_access_service import (
            resolve_current_aidp_access,
        )
        from ext_components.aidp.services.aidp_service import (
            get_aidp_kb_impl,
        )

        snapshot = await config_thread_manager.run(
            "control-io",
            ManagedTaskSpec(
                task_name="northbound-resolve-aidp-access",
                owner="management.services.northbound",
            ),
            resolve_current_aidp_access,
            server_url=AIDP_SERVER_URL,
            api_key=AIDP_API_KEY,
            user_id=ctx.user_id,
            tenant_id=agent_tenant_id,
            aidp_tenant_id="aidp",
        )
        rows = snapshot.accessible_rows
        items = []
        for row in rows:
            detail: Dict[str, Any] = {}
            resource_status = str(row.get("resource_status") or "ACTIVE")
            try:
                detail = await config_thread_manager.run(
                    "control-io",
                    ManagedTaskSpec(
                        task_name="northbound-get-aidp-knowledge-base",
                        owner="management.services.northbound",
                    ),
                    get_aidp_kb_impl,
                    AIDP_SERVER_URL,
                    AIDP_API_KEY,
                    str(row["kb_id"]),
                ) or {}
                resource_status = "ACTIVE"
            except Exception as exc:
                logger.warning(
                    "AIDP detail fetch failed for northbound knowledge list kb_id=%s: %s",
                    row["kb_id"],
                    exc,
                )
                resource_status = "UNAVAILABLE"
            items.append({
                "id": str(row["kb_id"]),
                "name": str(
                    detail.get("kds_name")
                    or detail.get("name")
                    or row.get("kds_name")
                    or row.get("name")
                    or row["kb_id"]
                ),
                "document_count": int(
                    detail.get("document_count") or row.get("document_count") or 0
                ),
                "chunk_count": int(detail.get("chunk_count") or row.get("chunk_count") or 0),
                "is_multimodal": (
                    detail.get("caption_enable", row.get("caption_enable")) in (1, "1", True)
                ),
                "resource_status": resource_status,
            })
        source = "aidp"
        tool_name = AIDP_TOOL_CLASS
        range_parameter = "kds_list"

    source_capabilities = capabilities["sources"][source]
    return {
        "message": "success",
        "data": {
            "agent_name": agent_name,
            "source": source,
            "tool_name": tool_name,
            "range_parameter": range_parameter,
            "max_select": source_capabilities["max_select"],
            "default_selected_ids": source_capabilities["default_range_values"],
            "knowledge_bases": items,
        },
        "requestId": ctx.request_id,
    }


async def update_conversation_title(ctx: NorthboundContext, conversation_id: int, title: str, meta_data: Optional[Dict[str, Any]] = None, idempotency_key: Optional[str] = None) -> Dict[str, Any]:
    composed_key: Optional[str] = None
    try:
        # Idempotency: avoid concurrent duplicate title update for same conversation
        composed_key = idempotency_key or _build_title_update_idempotency_key(
            ctx.tenant_id,
            conversation_id,
            title,
        )
        await idempotency_start(composed_key)

        update_conversation_title_service(conversation_id, title, ctx.user_id)

        if ctx.token_id > 0:
            try:
                log_token_usage(
                    token_id=ctx.token_id,
                    call_function_name="update_conversation_title",
                    related_id=conversation_id,
                    created_by=ctx.user_id,
                    metadata=meta_data,
                )
            except Exception as e:
                logger.warning(f"Failed to log token usage: {str(e)}")

        return {
            "message": "success",
            "data": conversation_id,
            "requestId": ctx.request_id,
            "idempotency_key": composed_key,
        }
    except LimitExceededError as _:
        raise LimitExceededError("Duplicate request is still running, please wait.")
    except ConversationNotFoundError:
        raise
    except Exception as e:
        raise Exception(f"Failed to update conversation title for conversation_id {conversation_id}: {str(e)}")
    finally:
        if composed_key:
            asyncio.create_task(_release_idempotency_after_delay(composed_key))


async def generate_conversation_title(
    ctx: NorthboundContext,
    conversation_id: int,
    question: str,
    language: str,
    model_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Generate and persist a conversation title from the user's question."""
    title = await generate_conversation_title_service(
        conversation_id=conversation_id,
        question=question,
        user_id=ctx.user_id,
        tenant_id=ctx.tenant_id,
        language=language,
        model_id=model_id,
    )
    return {"message": "success", "data": title, "requestId": ctx.request_id}
