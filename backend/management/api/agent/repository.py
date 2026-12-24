# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contracts.errors.exceptions import ResourceBindingError
import json
import logging
from http import HTTPStatus
from typing import Annotated, Literal, Optional

from contracts.agent.requests import AgentRepositoryListingCreateRequest
from contracts.errors.exceptions import (
    AgentToolImportError,
    SkillDuplicateError,
    UnauthorizedError,
)
from contracts.knowledge.scope import KnowledgeBaseResolution
from contracts.access.roles import has_any_role
from contracts.agent.skill import SkillResolution
from contracts.system.tag import TagAssignmentFilter
from fastapi import (
    APIRouter,
    Body,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from web.server.security_audit import record_security_event
from permission.authentication.session import (
    get_current_user_context,
    get_current_user_info,
    get_current_user_id,
)
from permission.authorization.roles import is_super_admin
from management.services.repository.agent.listing import (
    check_repository_import_precheck_impl,
    create_agent_repository_listing_impl,
    delete_official_agent_impl,
    get_agent_repository_icon_impl,
    get_agent_repository_listing_detail_impl,
    import_agent_from_repository_impl,
    list_agent_repository_listings_impl,
    list_agent_repository_tag_stats_impl,
    list_my_editable_agents_impl,
    list_official_agent_management_impl,
    update_agent_repository_status_impl,
    upload_agent_repository_icon_impl,
)
from management.services.repository.agent.sync import sync_official_agents
from nexent.core.concurrency import run_blocking
from starlette.responses import JSONResponse, Response

logger = logging.getLogger(__name__)
agent_repository_router = APIRouter(prefix="/repository/agent")


@agent_repository_router.post("/{agent_id}/versions/{version_no}/icon")
async def upload_agent_repository_icon_api(
    agent_id: int,
    version_no: int,
    http_request: Request,
    file: UploadFile = File(...),
    authorization: str = Header(None),
):
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        content = await file.read()
        result = await upload_agent_repository_icon_impl(agent_id, version_no, tenant_id, user_id, content)
        record_security_event(
            "agent_repository_icon_upload",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"agent_id": agent_id, "version_no": version_no, "filename": file.filename},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except ValueError as exc:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(exc)) from exc
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc


@agent_repository_router.get("/{agent_id}/versions/{version_no}/icon/{image_id}")
async def get_agent_repository_icon_api(
    agent_id: int,
    version_no: int,
    image_id: str,
    authorization: str = Header(None),
):
    try:
        _, tenant_id = get_current_user_id(authorization)
        content, content_type = await run_blocking(
            "repository-icon-read", get_agent_repository_icon_impl, agent_id, version_no, image_id, tenant_id,
            lane="control-io", owner="management.repository",
        )
        return Response(content=content, media_type=content_type)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc)) from exc
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc)) from exc


def _require_super_admin(user_role: str) -> None:
    if not is_super_admin(user_role):
        raise UnauthorizedError("Super admin role is required")


@agent_repository_router.get("/official/management")
async def list_official_agent_management_api(authorization: str = Header(None)):
    try:
        _, _, user_role = get_current_user_context(authorization)
        _require_super_admin(user_role)
        return JSONResponse(content={"items": list_official_agent_management_impl()})
    except UnauthorizedError as error:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(error))


@agent_repository_router.delete("/official/management/{agent_repository_id}")
async def delete_official_agent_api(
    agent_repository_id: int, http_request: Request, authorization: str = Header(None)
):
    try:
        user_id, _, user_role = get_current_user_context(authorization)
        _require_super_admin(user_role)
        result = delete_official_agent_impl(agent_repository_id, user_id)
        record_security_event(
            "agent_repository_official_delete",
            request=http_request,
            user_id=user_id,
            details={"repository_id": agent_repository_id},
        )
        return JSONResponse(content=result)
    except UnauthorizedError as error:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(error))


@agent_repository_router.post("/internal/official/sync")
async def sync_official_agents_api(
    request: Request,
    profiles: Optional[str] = Query(None),
):
    """Synchronize mounted official bundles from a container-local request."""
    client_host = request.client.host if request.client else None
    if client_host not in {"127.0.0.1", "::1"}:
        raise HTTPException(
            status_code=HTTPStatus.FORBIDDEN,
            detail="Official agent synchronization is only available locally",
        )
    try:
        kwargs = {}
        if profiles is not None:
            kwargs["profiles"] = profiles
        result = await sync_official_agents(**kwargs)
        return JSONResponse(content={"synchronized": len(result), "items": result})
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(error))


def _parse_tag_predicates(raw: str | None) -> list[TagAssignmentFilter]:
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("tag_predicates must be valid JSON") from error
    if not isinstance(payload, list):
        raise ValueError("tag_predicates must be a list")
    return [TagAssignmentFilter.model_validate(item) for item in payload]


@agent_repository_router.get("")
async def list_agent_repository_listings_api(
    status: Optional[str] = Query(None, description="Filter by listing status"),
    agent_id: Optional[int] = Query(None, description="Filter by source agent ID"),
    page: Annotated[int, Query(ge=1, description="Page number starting from 1")] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description="Page size from 1 to 100")] = 10,
    search: Optional[str] = Query(None, description="Filter by name, description, author, or tags"),
    search_tag_predicates: Optional[str] = Query(
        None,
        description="Structured tag predicates that expand text search matches",
    ),
    tag_predicates: Optional[str] = Query(
        None,
        description="Structured tag predicates encoded as JSON",
    ),
    tag: Optional[str] = Query(None, description="Filter by an exact tag"),
    sort_by_update_time: bool = Query(False, description="Sort by repository publish time descending"),
    sort_by_published_time: bool = Query(False, description="Sort by actual approval time descending"),
    sort_by_downloads: bool = Query(False, description="Sort by cumulative agent copies descending"),
    authorization: str = Header(None),
    ownership: Literal["created", "others"] | None = None,
):
    """List all marketplace repository listings with optional status filter."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        filters = {
            "status": status,
            "agent_id": agent_id,
            "page": page,
            "page_size": page_size,
            "search": search,
            "sort_by_update_time": sort_by_update_time,
            "user_id": user_id,
        }
        if sort_by_published_time:
            filters["sort_by_published_time"] = True
        if sort_by_downloads:
            filters["sort_by_downloads"] = True
        search_predicates = _parse_tag_predicates(search_tag_predicates)
        if search_predicates:
            filters["search_tag_predicates"] = search_predicates
        predicates = _parse_tag_predicates(tag_predicates)
        if predicates:
            filters["tag_predicates"] = predicates
        if tag:
            filters["tag"] = tag
        if ownership:
            filters["ownership"] = ownership
        result = list_agent_repository_listings_impl(tenant_id, **filters)
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except UnauthorizedError as e:
        logger.warning(f"Unauthorized agent repository listings access attempt: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValueError as e:
        logger.warning(f"Invalid agent repository listings request parameters: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))


@agent_repository_router.get("/tags")
async def list_agent_repository_tag_stats_api(authorization: str = Header(None)):
    """List shared repository tag values with counts for the caller tenant."""
    try:
        _, tenant_id = get_current_user_id(authorization)
        return JSONResponse(
            status_code=HTTPStatus.OK,
            content={"items": list_agent_repository_tag_stats_impl(tenant_id)},
        )
    except UnauthorizedError as e:
        logger.warning(f"Unauthorized agent repository tag-stat access: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))


@agent_repository_router.get("/mine")
async def list_my_editable_agents_api(
    ownership: Optional[str] = Query(
        "all",
        description="Filter by ownership: all / created / others",
    ),
    page: Annotated[int, Query(ge=1, description="Page number starting from 1")] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description="Page size from 1 to 100")] = 10,
    search: Optional[str] = Query(None, description="Filter by agent name or description"),
    new_agent_padding: bool = Query(
        False,
        description="Reserve first slot on page 1 for create-agent placeholder",
    ),
    agent_id: Optional[int] = Query(
        None,
        description="Filter to a single agent by agent_id",
    ),
    tag_predicates: Optional[str] = Query(
        None,
        description="Structured tag predicates encoded as JSON",
    ),
    search_tag_predicates: Optional[str] = Query(
        None,
        description="Structured tag predicates that expand text search matches",
    ),
    authorization: str = Header(None),
):
    """List editable draft agents for the current user with repository listing info."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        filters = {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "ownership": ownership or "all",
            "page": page,
            "page_size": page_size,
            "search": search,
            "new_agent_padding": new_agent_padding,
            "agent_id": agent_id,
        }
        predicates = _parse_tag_predicates(tag_predicates)
        if predicates:
            filters["tag_predicates"] = predicates
        search_predicates = _parse_tag_predicates(search_tag_predicates)
        if search_predicates:
            filters["search_tag_predicates"] = search_predicates
        result = await list_my_editable_agents_impl(**filters)
        from management.services.repository.reviews import attach_latest_reviews
        attach_latest_reviews(result["items"], "agent", "agent_id", user_id, tenant_id)
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except UnauthorizedError as e:
        logger.warning(f"Unauthorized my editable agents access attempt: {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValueError as e:
        logger.warning(f"Invalid my editable agents request parameters (ownership={ownership}): {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))


@agent_repository_router.get("/{agent_repository_id}")
async def get_agent_repository_listing_detail_api(
    agent_repository_id: int,
    authorization: str = Header(None),
):
    """Get detailed marketplace repository listing by primary key."""
    try:
        _, tenant_id = get_current_user_id(authorization)
        result = get_agent_repository_listing_detail_impl(
            agent_repository_id,
            tenant_id,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except UnauthorizedError as e:
        logger.warning(
            f"Unauthorized agent repository listing detail access attempt (id={agent_repository_id}): {str(e)}"
        )
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValueError as e:
        logger.warning(f"Agent repository listing not found (id={agent_repository_id}): {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))


@agent_repository_router.patch("/{agent_repository_id}/status")
async def update_agent_repository_status_api(
    agent_repository_id: int,
    http_request: Request,
    status: str = Body(
        ...,
        embed=True,
        description=(
            "New status: not_shared (未共享) / pending_review (待审核) / rejected (审核驳回) / shared (已共享)"
        ),
    ),
    notify_content: Optional[str] = Body(
        None,
        embed=True,
        description="Optional reviewer message for approve/reject notification",
    ),
    content: Optional[str] = Body(
        None,
        embed=True,
        description="Review opinion or resubmit note",
    ),
    authorization: str = Header(None),
):
    """Update marketplace repository listing status (share, unshare, approve, reject)."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        result = update_agent_repository_status_impl(
            agent_repository_id=agent_repository_id,
            status=status,
            user_id=user_id,
            tenant_id=tenant_id,
            notify_content=notify_content,
            content=content,
        )
        # Reviewer messages (notify_content/content) are free-form text and
        # stay out of the audit line.
        record_security_event(
            "agent_repository_status_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"repository_id": agent_repository_id, "status": status},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except UnauthorizedError as e:
        logger.warning(
            f"Unauthorized agent repository status update attempt "
            f"(id={agent_repository_id}, status={status}): {str(e)}"
        )
        # This is a business authorization denial, not an expired session.
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(e))
    except ValueError as e:
        logger.warning(f"Invalid agent repository status update (id={agent_repository_id}, status={status}): {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))


@agent_repository_router.post("/{agent_id}/versions/{version_no}")
async def create_agent_repository_listing_api(
    agent_id: int,
    version_no: int,
    http_request: Request,
    payload: Optional[AgentRepositoryListingCreateRequest] = Body(None),
    authorization: str = Header(None),
):
    """Create or update a marketplace repository listing from an agent version snapshot."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        card_fields = payload.model_dump(exclude_unset=True) if payload else None
        result = await create_agent_repository_listing_impl(
            agent_id=agent_id,
            tenant_id=tenant_id,
            user_id=user_id,
            version_no=version_no,
            card_fields=card_fields,
        )
        record_security_event(
            "agent_repository_listing_create",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"agent_id": agent_id, "version_no": version_no},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except UnauthorizedError as e:
        logger.warning(
            f"Unauthorized agent repository listing creation attempt "
            f"(agent_id={agent_id}, version_no={version_no}): {str(e)}"
        )
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValueError as e:
        logger.warning(
            f"Invalid agent repository listing creation parameters "
            f"(agent_id={agent_id}, version_no={version_no}): {str(e)}"
        )
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))


@agent_repository_router.get("/{agent_repository_id}/import_precheck")
async def check_repository_import_precheck_api(
    agent_repository_id: int,
    http_request: Request,
    authorization: str = Header(None),
):
    """Precheck import dependencies for a shared marketplace listing."""
    try:
        _, tenant_id, language = get_current_user_info(authorization, http_request)
        result = check_repository_import_precheck_impl(
            agent_repository_id=agent_repository_id,
            tenant_id=tenant_id,
            language=language,
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except UnauthorizedError as e:
        logger.warning(f"Unauthorized agent repository import precheck attempt (id={agent_repository_id}): {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except ValueError as e:
        logger.warning(f"Agent repository import precheck failed (id={agent_repository_id}): {str(e)}")
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))


@agent_repository_router.post("/{agent_repository_id}/import")
async def import_agent_from_repository_api(
    agent_repository_id: int,
    http_request: Request,
    payload: Optional[object] = Body(default=None),
    authorization: Optional[str] = Header(None),
):
    """Import an agent tree from a marketplace repository listing into the current tenant."""
    try:
        user_id, tenant_id, language = get_current_user_info(authorization, http_request)
        skill_resolutions = None
        model_ids = None
        embedding_model_ids = None
        knowledge_base_resolutions = None
        if isinstance(payload, list):
            skill_resolutions = [SkillResolution.model_validate(item) for item in payload]
        elif isinstance(payload, dict):
            skill_resolutions = [
                SkillResolution.model_validate(item) for item in (payload.get("skill_resolutions") or [])
            ] or None
            model_ids = payload.get("model_ids")
            embedding_model_ids = payload.get("embedding_model_ids")
            knowledge_base_resolutions = [
                KnowledgeBaseResolution.model_validate(item)
                for item in (payload.get("knowledge_base_resolutions") or [])
            ] or None

        result = await import_agent_from_repository_impl(
            agent_repository_id=agent_repository_id,
            tenant_id=tenant_id,
            authorization=authorization,
            skill_resolutions=skill_resolutions,
            model_ids=model_ids,
            embedding_model_ids=embedding_model_ids,
            knowledge_base_resolutions=knowledge_base_resolutions,
            user_id=user_id,
            return_root_id=True,
            language=language,
        )
        record_security_event(
            "agent_repository_import",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"repository_id": agent_repository_id},
        )
        return JSONResponse(status_code=HTTPStatus.OK, content=result)
    except UnauthorizedError as e:
        logger.warning(f"Unauthorized agent repository import attempt (id={agent_repository_id}): {str(e)}")
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(e))
    except SkillDuplicateError as exc:
        logger.warning(f"Skill duplicate on repository import (id={agent_repository_id}): {exc.duplicate_names}")
        raise HTTPException(
            status_code=HTTPStatus.CONFLICT,
            detail={
                "type": "skill_duplicate",
                "duplicate_skills": exc.duplicate_names,
            },
        )
    except AgentToolImportError as e:
        logger.warning("Agent repository tool validation failed (id=%s): %s", agent_repository_id, e)
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail=str(e))
    except ResourceBindingError as exc:
        # A tool of the listing belongs to an MCP service the installer cannot use.
        logger.warning(
            "Agent repository import refused, a tool service is not visible (id=%s, code=%s)",
            agent_repository_id,
            exc.code,
        )
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": exc.code})
    except ValueError as e:
        logger.warning(f"Agent repository listing not found for import (id={agent_repository_id}): {str(e)}")
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(e))
