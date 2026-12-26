# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import logging
from http import HTTPStatus
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, Request, UploadFile
from pydantic import ValidationError as PydanticValidationError
from starlette.responses import JSONResponse, Response

from contracts.constants.constants import ASSET_OWNER_SKILL_VIEW_DENIED, _NOT_FOUND_TEXT
from contracts.errors.exceptions import (
    AppException,
    ForbiddenError,
    SkillException,
    UnauthorizedError,
    ValidationError,
)
from contracts.constants.environment import ENABLE_AGENT_WORKBENCH
from contracts.access.resource_grant import ResourceGrantRequest
from contracts.agent.skill import SkillCreateRequest, SkillInstanceInfoRequest, SkillUpdateRequest
from infrastructure.skill_access import grant_request_items, skill_grant_items
from management.services.skill.permission import skill_access
from permission.authorization.dependencies import require
from permission.authorization.models import CurrentUser
from contracts.errors.exceptions import RunModelControlsError
from management.services.permission.asset_owner import can_view_skill
from web.server.security_audit import AUDIT_DETAIL_LIST_LIMIT, record_security_event
from contracts.errors.exceptions import AgentDraftEditError, ResourceBindingError
from management.services.agent.authorization import require_agent_draft_edit
from management.services.conversation.creation_history import (
    prepare_creation_history,
    persist_creation_stream,
)
from contracts.agent.skill import InstallSkillsRequest
from permission.authentication.session import get_current_user_id
from management.services.skill.service import SkillService, UnsupportedSkillFilePreview
from management.services.skill.transfer import get_official_skills_with_status, install_skills_from_zip_for_tenant, update_skill_list
from permission.authentication.session import get_current_user_info
from management.utils.managed_read import managed_read
from permission.resources.access import resource_read_tenant


logger = logging.getLogger(__name__)


router = APIRouter(prefix="/skills", tags=["skills"])


def _asset_owner_skill_view_denied_response(skill: Optional[Dict[str, Any]], tenant_id: str):
    """Return a denial JSONResponse when the caller cannot view an ASSET_OWNER-scoped skill."""
    if skill and not can_view_skill(tenant_id, skill.get("tenant_id")):
        return JSONResponse(content=ASSET_OWNER_SKILL_VIEW_DENIED)
    return None


def _build_skill_update_data(request: SkillUpdateRequest) -> Dict[str, Any]:
    update_data: Dict[str, Any] = {}
    for field_name in (
        "name",
        "description",
        "content",
        "tags",
        "source",
        "group_ids",
        "ingroup_permission",
        "grant",
        "config_schemas",
        "config_values",
    ):
        value = getattr(request, field_name)
        if value is not None:
            update_data[field_name] = value
    if request.base_version_id is not None:
        update_data["base_version_id"] = request.base_version_id
    if request.expected_catalog_id is not None:
        update_data["expected_catalog_id"] = request.expected_catalog_id
    if request.files is not None:
        update_data["files"] = [f.model_dump() for f in request.files]
    if request.deleted_files is not None:
        update_data["deleted_files"] = request.deleted_files
    return update_data


def _form_grant(grant: Optional[str]) -> Optional[ResourceGrantRequest]:
    """Validate the JSON ``grant`` field of a multipart request like a JSON body field."""
    if not grant:
        return None
    try:
        return ResourceGrantRequest.model_validate_json(grant)
    except PydanticValidationError as exc:
        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail=json.loads(exc.json())) from exc


def _skill_not_found(identifier) -> HTTPException:
    return HTTPException(status_code=404, detail=f"Skill not found: {identifier}")


def _require_visible_skill(skill: Dict[str, Any], user_id: str, identifier, http_request: Request) -> None:
    """Refuse a skill the caller holds no grant for.

    Access comes from the unified grant table. The skill is answered as not
    found, the same way the list leaves it out. A reader of the whole tenant
    inventory (``resource.inventory:read``) keeps reading every skill.
    """
    if resource_read_tenant(http_request, shared=True):
        return
    if skill_access(skill, user_id) is None:
        raise _skill_not_found(identifier)


@router.get("")
@managed_read
def list_skills(
    tenant_id: Optional[str] = Query(None, description="Tenant ID for super admin to query specific tenant's skills"),
    authorization: Optional[str] = Header(None),
    request: Request = None,
    include_content: bool = Query(False, description="Include skill bodies in the list response"),
    view: Literal["full", "mount"] = Query(
        "full", description="Use mount for metadata without Skill content or tool associations"
    ),
) -> JSONResponse:
    """List all available skills for the current tenant (or a specific tenant for super admin)."""
    try:
        user_id, current_tenant_id = get_current_user_id(authorization)
        # Super admin can query a specific tenant's skills; otherwise use current user's tenant
        inventory_tenant = resource_read_tenant(request, shared=True)
        effective_tenant_id = inventory_tenant or tenant_id or current_tenant_id
        service = SkillService(tenant_id=effective_tenant_id)
        list_options = {"for_mount": True} if view == "mount" else {}
        if inventory_tenant:
            fields = ("skill_id", "name", "description", "source", "tags", "update_time")
            if view == "mount":
                fields += ("group_ids",)
            skills = [
                {field: skill.get(field) for field in fields}
                for skill in service.list_skills(include_content=False, **list_options)
            ]
            return JSONResponse(content={"skills": skills})
        skills = service.list_visible_skills(
            tenant_id=effective_tenant_id,
            user_id=user_id,
            include_content=include_content,
            **list_options,
        )
        if view == "mount" and skills:
            from permission.resources.denylist import load_tool_denylist

            policy = load_tool_denylist(effective_tenant_id)
            for skill in skills:
                skill["blocked_by_denylist"] = policy.blocks_skill(skill.get("name"), skill.get("skill_id"))
        return JSONResponse(content={"skills": skills})
    except HTTPException:
        raise
    except SkillException as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Error listing skills: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/official")
async def list_official_skills(
    tenant_id: Optional[str] = Query(None, description="Tenant ID for super admin to query specific tenant's skills"),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """List all official skills with installation status for the current tenant (or a specific tenant for super admin).

    Returns skills that have source='official', each with a status field:
      - installable: skill exists globally but not yet installed for this tenant
      - installed: skill already exists for this tenant
    """
    try:
        _, current_tenant_id = get_current_user_id(authorization)
        effective_tenant_id = tenant_id if tenant_id else current_tenant_id
        skills = get_official_skills_with_status(tenant_id=effective_tenant_id)
        return JSONResponse(content={"skills": skills})
    except Exception as e:
        logger.error(f"Error listing official skills: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/install")
async def install_skills(
    request: InstallSkillsRequest,
    http_request: Request,
    tenant_id: Optional[str] = Query(
        None, description="Tenant ID for super admin to install skills for a specific tenant"
    ),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """Install official skills for the current tenant (or a specific tenant for super admin).

    Uses ZIP-based installation for each skill name provided.
    Existing official skills are refreshed from the bundled ZIP. Same-name
    custom skills are preserved.
    """
    try:
        user_id, current_tenant_id = get_current_user_id(authorization)
        effective_tenant_id = tenant_id if tenant_id else current_tenant_id
        installed_names = install_skills_from_zip_for_tenant(
            skill_names=request.skill_names, tenant_id=effective_tenant_id, user_id=user_id, locale=request.locale
        )
        record_security_event(
            "skill_install",
            request=http_request,
            user_id=user_id,
            tenant_id=effective_tenant_id,
            details={"skill_names": request.skill_names[:AUDIT_DETAIL_LIST_LIMIT] if request.skill_names else None},
        )
        return JSONResponse(
            content={
                "message": "Skills installed successfully",
                "installed": installed_names,
                "total": len(installed_names),
            }
        )
    except AppException:
        raise
    except Exception as e:
        logger.error(f"Error installing skills: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("")
async def create_skill(
    request: SkillCreateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Create a new skill (JSON format)."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)

        # Convert tool_names to tool_ids if provided
        tool_ids = request.tool_ids or []
        if request.tool_names:
            raise NotImplementedError("Tool names are not supported for skill creation")

        skill_data = {
            "name": request.name,
            "description": request.description,
            "content": request.content,
            "tool_ids": tool_ids,
            "tags": request.tags,
            "source": request.source,
            "config_schemas": request.config_schemas,
            "config_values": request.config_values,
            "files": request.files if request.files else [],
        }
        # ``grant`` states the grants; the legacy group fields are still converted.
        skill = service.create_skill(
            skill_data,
            tenant_id=tenant_id,
            user_id=user_id,
            grant_items=skill_grant_items(request),
        )
        # Skill body/description/config_values are free-form content and
        # never reach the log; name and source identify the skill.
        record_security_event(
            "skill_create",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"skill_name": request.name, "source": request.source},
        )
        return JSONResponse(content=skill, status_code=201)
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except AppException:
        raise
    except ValidationError as e:
        # A grant the grant service refuses answers as it does for every other resource type.
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
    except SkillException as e:
        error_msg = str(e).lower()
        if "already exists" in error_msg:
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating skill: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/upload")
async def create_skill_from_file(
    http_request: Request,
    file: UploadFile = File(..., description="SKILL.md file or ZIP archive"),
    skill_name: Optional[str] = Form(None, description="Optional skill name override"),
    source: Optional[str] = Form("custom", description="Skill source"),
    grant: Optional[str] = Form(None, description="Grants of the new skill as JSON"),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """Create a skill from file upload.

    Supports two formats:
    - Single SKILL.md file: Extracts metadata and saves directly
    - ZIP archive: Contains SKILL.md plus scripts/assets folders
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        # An invalid grant is refused before any file is parsed or written.
        grant_request = _form_grant(grant)
        grant_items = None if grant_request is None else grant_request_items(grant_request)

        service = SkillService(tenant_id=tenant_id)
        content = await file.read()

        file_type = "auto"
        if file.filename:
            if file.filename.endswith(".zip"):
                file_type = "zip"
            elif file.filename.endswith(".md"):
                file_type = "md"

        skill = service.create_skill_from_file(
            file_content=content,
            skill_name=skill_name,
            file_type=file_type,
            source=source,
            user_id=user_id,
            tenant_id=tenant_id,
            grant_items=grant_items,
        )
        # File content never reaches the log; filename/source identify the upload.
        record_security_event(
            "skill_upload",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"filename": file.filename, "skill_name": skill_name, "source": source},
        )
        return JSONResponse(content=skill, status_code=201)
    except HTTPException:
        # The grant of an invalid upload was refused above; keep its 422.
        raise
    except UnauthorizedError as e:
        logger.warning(f"Unauthorized: {e}")
        raise HTTPException(status_code=401, detail=str(e))
    except AppException:
        raise
    except ValidationError as e:
        # A grant the grant service refuses answers as it does for every other resource type.
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except SkillException as e:
        error_msg = str(e).lower()
        logger.warning(f"SkillException: {e}")
        if "already exists" in error_msg:
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error: {type(e).__name__}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{skill_name}/files")
async def get_skill_file_tree(
    skill_name: str, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Get file tree structure of a skill."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)
        skill = service.get_skill_visibility_metadata(skill_name)
        if not skill:
            raise _skill_not_found(skill_name)

        denied = _asset_owner_skill_view_denied_response(skill, tenant_id)
        if denied:
            return denied
        _require_visible_skill(skill, user_id, skill_name, http_request)

        tree = service.get_skill_file_tree(skill_name)
        if not tree:
            raise HTTPException(status_code=404, detail=f"Skill not found: {skill_name}")
        return JSONResponse(content=tree)
    except HTTPException:
        raise
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except SkillException as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Error getting skill file tree: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{skill_name}/files/{file_path:path}")
async def get_skill_file_content(
    skill_name: str, file_path: str, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Get content of a specific file within a skill.

    Args:
        skill_name: Name of the skill
        file_path: Relative path to the file within the skill directory
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)
        skill = service.get_skill(skill_name)
        if not skill:
            raise _skill_not_found(skill_name)

        denied = _asset_owner_skill_view_denied_response(skill, tenant_id)
        if denied:
            return denied
        _require_visible_skill(skill, user_id, skill_name, http_request)

        content = service.get_skill_file_content(skill_name, file_path)
        if content is None:
            raise HTTPException(status_code=404, detail=f"File not found: {file_path}")
        return JSONResponse(
            content={
                "status": "readable",
                "content": str(content),
                "encoding": getattr(content, "encoding", "utf-8"),
            }
        )
    except HTTPException:
        raise
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except UnsupportedSkillFilePreview as e:
        raise HTTPException(status_code=415, detail=str(e))
    except SkillException as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Error getting skill file content: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{skill_id:int}/export")
def export_visible_skill(skill_id: int, authorization: Optional[str] = Header(None)) -> Response:
    """Return an importable ZIP for a local skill visible to the caller."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        archive = SkillService(tenant_id=tenant_id).export_visible_skill(skill_id, user_id, tenant_id)
    except ForbiddenError as exc:
        raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=str(exc)) from exc
    except UnauthorizedError as exc:
        raise HTTPException(status_code=HTTPStatus.UNAUTHORIZED, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail=str(exc)) from exc
    return Response(
        content=archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="skill-{skill_id}.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.put(
    "/{skill_name}/upload",
    responses={403: {"description": "Not authorized to update this skill"}},
)
async def update_skill_from_file(
    skill_name: str,
    http_request: Request,
    file: UploadFile = File(..., description="SKILL.md file or ZIP archive"),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """Update a skill from file upload.

    Supports both SKILL.md and ZIP formats.
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)

        content = await file.read()

        file_type = "auto"
        if file.filename:
            if file.filename.endswith(".zip"):
                file_type = "zip"
            elif file.filename.endswith(".md"):
                file_type = "md"

        skill = service.update_skill_from_file(
            skill_name=skill_name, file_content=content, file_type=file_type, user_id=user_id, tenant_id=tenant_id
        )
        # File content never reaches the log.
        record_security_event(
            "skill_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"skill_name": skill_name, "filename": file.filename},
        )
        return JSONResponse(content=skill)
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except AppException:
        raise
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except SkillException as e:
        if _NOT_FOUND_TEXT in str(e).lower():
            raise HTTPException(status_code=404, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error updating skill from file: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


def _project_instance(instance, skill, tenant_id, *, merge_template=False):
    instance.update(skill_name=skill.get("name"), skill_description=skill.get("description", ""),
                    skill_content=skill.get("content", ""))
    projection = None
    if skill.get("config_source") == "tool":
        from management.services.skill.shared_tool import project_skill_config

        projection = project_skill_config(
            skill, tenant_id, agent_id=instance["agent_id"], version_no=instance.get("version_no", 0), instance=instance,
        )
    if projection is not None:
        instance.update(projection)
        return
    instance["config_schemas"] = skill.get("config_schemas") or []
    defaults, overrides = skill.get("config_values") or {}, instance.get("config_values") or {}
    instance["config_values"] = {**defaults, **overrides} if merge_template else overrides or defaults


@router.get("/instance")
async def get_skill_instance(
    agent_id: int = Query(..., description="Agent ID"),
    skill_id: int = Query(..., description="Skill ID"),
    version_no: int = Query(0, description="Version number (0 for draft)"),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """Get a specific skill instance for an agent."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)

        service = SkillService(tenant_id=tenant_id)
        instance = service.get_skill_instance(
            agent_id=agent_id, skill_id=skill_id, tenant_id=tenant_id, version_no=version_no
        )

        skill = service.get_skill_by_id(skill_id, tenant_id)
        if not instance and skill and skill.get("config_source") == "tool" and version_no == 0:
            user_id, _ = get_current_user_id(authorization)
            require_agent_draft_edit(agent_id=agent_id, tenant_id=tenant_id, user_id=user_id)
            if not any(item["skill_id"] == skill_id for item in service.list_visible_skills(tenant_id=tenant_id, user_id=user_id)):
                raise HTTPException(status_code=404, detail="Skill not found")
            instance = {"agent_id": agent_id, "skill_id": skill_id, "version_no": 0, "enabled": False}
        if not instance:
            raise HTTPException(
                status_code=404, detail=f"Skill instance not found for agent {agent_id} and skill {skill_id}"
            )
        if skill and skill_access(skill, user_id) is not None:
            _project_instance(instance, skill, tenant_id, merge_template=True)

        return JSONResponse(content=instance)
    except AgentDraftEditError as e:
        raise HTTPException(status_code=403, detail={"code": e.code}) from e
    except ResourceBindingError as e:
        raise HTTPException(status_code=400, detail={"code": e.code}) from e
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting skill instance: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/instance/update")
async def update_skill_instance(
    request: SkillInstanceInfoRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Create or update a skill instance for a specific agent.

    This allows customizing skill content for a specific agent without
    modifying the global skill definition.
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        if request.version_no != 0:
            raise AgentDraftEditError("agent_not_draft")
        require_agent_draft_edit(
            agent_id=request.agent_id,
            tenant_id=tenant_id,
            user_id=user_id,
        )

        service = SkillService(tenant_id=tenant_id)
        skill = next(
            (
                item
                for item in service.list_visible_skills(
                    tenant_id=tenant_id,
                    user_id=user_id,
                )
                if item.get("skill_id") == request.skill_id
            ),
            None,
        )
        if not skill:
            raise ResourceBindingError("resource_not_visible")

        # Create or update skill instance
        instance = service.create_or_update_skill_instance(
            skill_info=request, tenant_id=tenant_id, user_id=user_id, version_no=request.version_no
        )

        _project_instance(instance, skill, tenant_id, merge_template=True)

        # config_values may embed secrets and never reaches the log.
        record_security_event(
            "skill_instance_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"skill_id": request.skill_id, "agent_id": request.agent_id, "enabled": request.enabled},
        )
        return JSONResponse(content={"message": "Skill instance updated", "instance": instance})
    except (AgentDraftEditError, ResourceBindingError) as exc:
        status_code = (
            HTTPStatus.FORBIDDEN
            if exc.code in {"agent_read_only", "agent_deleted"}
            else HTTPStatus.NOT_FOUND
            if exc.code in {"agent_not_found", "resource_not_visible"}
            else HTTPStatus.BAD_REQUEST
        )
        raise HTTPException(
            status_code=status_code,
            detail={
                "code": exc.code,
                "message": "The requested draft resource cannot be updated.",
            },
        ) from exc
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except HTTPException:
        raise
    except (SkillException, ValidationError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Error updating skill instance (%s)", type(e).__name__)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/instance/list")
async def list_skill_instances(
    agent_id: int = Query(..., description="Agent ID to query skill instances"),
    version_no: int = Query(0, description="Version number (0 for draft)"),
    authorization: Optional[str] = Header(None),
) -> JSONResponse:
    """List all skill instances for a specific agent."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)

        service = SkillService(tenant_id=tenant_id)

        instances = service.list_skill_instances(agent_id=agent_id, tenant_id=tenant_id, version_no=version_no)

        for instance in instances:
            skill = service.get_skill_by_id(instance.get("skill_id"), tenant_id)
            if skill and skill_access(skill, user_id) is not None:
                _project_instance(instance, skill, tenant_id)

        return JSONResponse(content={"instances": instances})
    except AgentDraftEditError as e:
        raise HTTPException(status_code=403, detail={"code": e.code}) from e
    except ResourceBindingError as e:
        raise HTTPException(status_code=400, detail={"code": e.code}) from e
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        logger.error(f"Error listing skill instances: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/scan_skill")
async def scan_and_update_skill(authorization: Optional[str] = Header(None)):
    """Scan local skill directories and update skill list in database."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        await update_skill_list(tenant_id=tenant_id, user_id=user_id)
        return JSONResponse(
            status_code=HTTPStatus.OK, content={"message": "Successfully update skill", "status": "success"}
        )
    except Exception as e:
        logger.error(f"Failed to update skill: {e}")
        raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, detail="Failed to update skill")


@router.get("/{skill_id:int}")
async def get_skill_by_id(
    skill_id: int, http_request: Request, authorization: Optional[str] = Header(None),
    latest: bool = False,
) -> JSONResponse:
    """Get a specific skill by ID."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)
        skill = service.get_skill_by_id(skill_id, tenant_id=tenant_id)
        if not skill:
            raise _skill_not_found(skill_id)
        _require_visible_skill(skill, user_id, skill_id, http_request)
        if latest:
            from management.services.skill.versions import include_latest

            include_latest(skill, tenant_id, user_id)
        return JSONResponse(content=skill)
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except SkillException as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.exception("Error getting skill by ID %s", skill_id)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{skill_id:int}/versions")
def skill_history(skill_id: int, version_id: Optional[int] = None, authorization: Optional[str] = Header(None)):
    """List permitted releases or inspect one selected package."""
    from management.services.skill.versions import history

    user, tenant = get_current_user_id(authorization)
    return history(tenant, user, skill_id, version_id)


@router.put(
    "/{skill_id:int}",
    responses={
        400: {"description": "No fields to update or invalid skill data"},
        401: {"description": "Unauthorized"},
        403: {"description": "Not authorized to update this skill"},
        404: {"description": "Skill not found"},
        500: {"description": "Internal server error"},
    },
)
async def update_skill_by_id(
    skill_id: int, request: SkillUpdateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Update an existing skill by ID."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)
        update_data = _build_skill_update_data(request)

        if not update_data:
            raise HTTPException(status_code=400, detail="No fields to update")

        skill = service.update_skill_by_id(
            skill_id,
            update_data,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        # patch_keys carries field names only; content/config_values values
        # are free-form and never reach the log.
        record_security_event(
            "skill_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"skill_id": skill_id, "patch_keys": sorted(update_data.keys())[:AUDIT_DETAIL_LIST_LIMIT]},
        )
        return JSONResponse(content=skill)
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValidationError as e:
        # A grant the grant service refuses answers as it does for every other resource type.
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
    except SkillException as e:
        if _NOT_FOUND_TEXT in str(e).lower():
            raise HTTPException(status_code=404, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error updating skill by ID %s", skill_id)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{skill_name}")
async def get_skill(
    skill_name: str, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Get a specific skill by name."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)
        skill = service.get_skill(skill_name, tenant_id=tenant_id)
        if not skill:
            raise _skill_not_found(skill_name)
        _require_visible_skill(skill, user_id, skill_name, http_request)
        return JSONResponse(content=skill)
    except HTTPException:
        raise
    except SkillException as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Error getting skill {skill_name}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.put(
    "/{skill_name}",
    responses={403: {"description": "Not authorized to update this skill"}},
)
async def update_skill(
    skill_name: str, request: SkillUpdateRequest, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Update an existing skill.

    Audit field updated_by is set from the authenticated user only; it is not read from the JSON body.
    """
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)
        update_data = {}
        if request.description is not None:
            update_data["description"] = request.description
        if request.content is not None:
            update_data["content"] = request.content
        if request.tags is not None:
            update_data["tags"] = request.tags
        if request.source is not None:
            update_data["source"] = request.source
        if request.config_schemas is not None:
            update_data["config_schemas"] = request.config_schemas
        if request.config_values is not None:
            update_data["config_values"] = request.config_values
        if request.grant is not None:
            update_data["grant"] = request.grant
        if request.files is not None:
            update_data["files"] = [f.model_dump() for f in request.files]
        if request.deleted_files is not None:
            update_data["deleted_files"] = request.deleted_files

        if not update_data:
            raise HTTPException(status_code=400, detail="No fields to update")

        skill = service.update_skill(
            skill_name,
            update_data,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        # patch_keys carries field names only; values never reach the log.
        record_security_event(
            "skill_update",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"skill_name": skill_name, "patch_keys": sorted(update_data.keys())[:AUDIT_DETAIL_LIST_LIMIT]},
        )
        return JSONResponse(content=skill)
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValidationError as e:
        # A grant the grant service refuses answers as it does for every other resource type.
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST, detail={"code": "VALIDATION_ERROR"}) from e
    except SkillException as e:
        if _NOT_FOUND_TEXT in str(e).lower():
            raise HTTPException(status_code=404, detail=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating skill {skill_name}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")


@router.delete(
    "/{skill_name}",
    responses={403: {"description": "Not authorized to delete this skill"}},
)
async def delete_skill(
    skill_name: str, http_request: Request, authorization: Optional[str] = Header(None)
) -> JSONResponse:
    """Delete a skill."""
    try:
        user_id, tenant_id = get_current_user_id(authorization)
        service = SkillService(tenant_id=tenant_id)
        service.delete_skill(skill_name, tenant_id=tenant_id, user_id=user_id)
        record_security_event(
            "skill_delete",
            request=http_request,
            user_id=user_id,
            tenant_id=tenant_id,
            details={"skill_name": skill_name},
        )
        return JSONResponse(content={"message": f"Skill {skill_name} deleted successfully"})
    except UnauthorizedError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except SkillException as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error deleting skill {skill_name}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error")
