# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Services for the independently configured AIDP search connector."""

import logging
from hmac import compare_digest
from typing import Any, Dict, Tuple
from urllib.parse import quote, urljoin, urlparse, urlunparse

import httpx
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.ind_aidp_images import (
    IndependentAidpServiceError as IndependentAidpServiceError,
)
from infrastructure.ind_aidp_images import (
    _decode_image_ref,
    _normalize_image_path,
    _validate_tenant_id,
    ind_aidp_skill_revision,
    ind_aidp_workbench_revision,
)
from infrastructure.ind_aidp_images import (
    create_ind_aidp_image_url_builder as create_ind_aidp_image_url_builder,
)
from infrastructure.local_tool_execution import catalog_tool_parameters
from infrastructure.rdb.local_tool_records import read_skill_derived_local_tools
from infrastructure.rdb.workbench_skill_records import read_workbench_derived_tools, read_workbench_skill_rows
from infrastructure.redis.workbench_debug_grant import WorkbenchDebugGrantUnavailable, read_workbench_debug_grant
from nexent.core.concurrency import run_blocking
from pydantic import ValidationError as PayloadValidationError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import WorkbenchDebugSkillLookup, WorkbenchSkillLookup
from contracts.errors.exceptions import ValidationError
from management.db.conversation.prepared_turn import read_workbench_image_mounts
from management.db.tool.repository import query_tool_instances_by_id, query_tools_by_ids


logger = logging.getLogger("ind_aidp_service")

_IMAGE_CLASS_NAME = "IndependentAidpSearchTool"
_MAX_IMAGE_SIZE = 20 * 1024 * 1024


def _normalize_base_url(server_url: str) -> str:
    if not isinstance(server_url, str) or not server_url.strip():
        raise ValueError("server_url is required")
    normalized = server_url.strip().rstrip("/")
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("server_url must be an absolute HTTP or HTTPS URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("server_url cannot contain credentials, query parameters, or a fragment")
    return normalized


async def fetch_ind_aidp_knowledge_bases_impl(
    server_url: str,
    api_key: str,
    tenant_id: str = "aidp",
    page: int = 1,
    page_size: int = 100,
    keyword: str | None = None,
) -> Dict[str, Any]:
    """Return a page of knowledge bases using caller-supplied AIDP credentials."""
    base_url = _normalize_base_url(server_url)
    aidp_tenant_id = _validate_tenant_id(tenant_id)
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("api_key is required")
    list_url = urljoin(
        f"{base_url}/",
        f"KnowledgeBase/Tenants/{quote(aidp_tenant_id, safe='')}/KnowledgeBases",
    )
    try:
        async with httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=False,
            trust_env=False,
            verify=False,
        ) as client:
            async def fetch_page(number: int, size: int) -> Dict[str, Any]:
                response = await client.get(
                    list_url,
                    params={"page": number, "page_size": size},
                    headers={"Authorization": f"Bearer {api_key.strip()}"},
                )
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict):
                    raise IndependentAidpServiceError("AIDP knowledge-base response must be an object")
                return result

            needle = (keyword or "").strip().casefold()
            if not needle:
                return await fetch_page(page, page_size)

            # The picker also searches ids and descriptions, which the
            # upstream name filter does not cover.
            offset = (page - 1) * page_size
            matches = []
            total = 0
            current = 1
            seen = set()
            while True:
                result = await fetch_page(current, 100)
                rows = result.get("value") or []
                previous = len(seen)
                for row in rows:
                    if not isinstance(row, dict) or row.get("kds_id") in seen:
                        continue
                    seen.add(row.get("kds_id"))
                    if any(needle in str(row.get(key) or "").casefold()
                           for key in ("kds_id", "kds_name", "description")):
                        if offset <= total < offset + page_size:
                            matches.append(row)
                        total += 1
                count = result.get("total_count")
                more = result.get("has_more")
                if more is None:
                    more = current * 100 < count if isinstance(count, int) else len(rows) >= 100
                if not more or len(seen) == previous:
                    break
                current += 1
            return {"value": matches, "total_count": total, "has_more": offset + page_size < total}
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in {401, 403}:
            raise IndependentAidpServiceError("AIDP authentication failed") from exc
        raise IndependentAidpServiceError(f"AIDP knowledge-base API returned HTTP {status}") from exc
    except httpx.RequestError as exc:
        raise IndependentAidpServiceError(f"AIDP connection failed: {exc}") from exc
    except ValueError as exc:
        raise IndependentAidpServiceError("AIDP knowledge-base API returned invalid JSON") from exc


def _read_skill_image_params(payload: dict) -> dict:
    scope = (int(payload["agent_id"]), int(payload["version_no"]), str(payload["tenant_id"]))
    tool_id = int(payload["tool_id"])
    try:
        matches = [
            row for row in read_skill_derived_local_tools(*scope, ["ind_aidp_search"])
            if row["tool_id"] == tool_id and row["class_name"] == _IMAGE_CLASS_NAME
        ]
    except ValidationError as exc:
        raise IndependentAidpServiceError("Independent AIDP skill tool changed") from exc
    if len(matches) != 1:
        raise IndependentAidpServiceError("Independent AIDP skill tool is unavailable")
    row = matches[0]
    params = catalog_tool_parameters(row)
    revision = ind_aidp_skill_revision(*scope, tool_id, row["skill_instance_ids"], params)
    supplied = payload["skill_revision"]
    if not isinstance(supplied, str) or not compare_digest(revision, supplied):
        raise IndependentAidpServiceError("Independent AIDP skill tool changed")
    return params


def _read_workbench_image_params(payload: dict, actor: ServicePrincipal | None) -> dict:
    if actor is None or actor.tenant_id != payload["tenant_id"]:
        raise IndependentAidpServiceError("Independent AIDP Workbench tool is unavailable")
    try:
        scope = payload["workbench"]
        if isinstance(scope, dict) and "conversation_id" in scope:
            lookup = WorkbenchSkillLookup.model_validate(scope)
        else:
            lookup = WorkbenchDebugSkillLookup.model_validate(scope)
        tool_id = int(payload["tool_id"])
        if (lookup.agent_id, lookup.agent_version) != (payload["agent_id"], payload["version_no"]):
            raise ValueError("Inconsistent Workbench image scope")
        if isinstance(lookup, WorkbenchDebugSkillLookup):
            grant = read_workbench_debug_grant(lookup, actor)
            mounts = {mount.skill_id: mount.config_values for mount in grant.mounts} if grant is not None else None
        else:
            mounts = read_workbench_image_mounts(lookup, actor.user_id, actor.tenant_id)
        if mounts is None:
            raise IndependentAidpServiceError("Independent AIDP Workbench tool is unavailable")
        rows = read_workbench_skill_rows(lookup.agent_id, lookup.agent_version, actor, mounts)
        tools = read_workbench_derived_tools(lookup.agent_id, lookup.agent_version, actor.tenant_id, list(rows.values()))
        matches = [row for row in tools if row["tool_id"] == tool_id and row["class_name"] == _IMAGE_CLASS_NAME]
    except (PayloadValidationError, ValidationError, TypeError, ValueError) as exc:
        raise IndependentAidpServiceError("Independent AIDP Workbench tool changed") from exc
    except (RedisError, SQLAlchemyError, WorkbenchDebugGrantUnavailable) as exc:
        raise IndependentAidpServiceError("Independent AIDP Workbench tool is unavailable") from exc
    if len(matches) != 1:
        raise IndependentAidpServiceError("Independent AIDP Workbench tool is unavailable")
    row = matches[0]
    params = catalog_tool_parameters(row)
    revision = ind_aidp_workbench_revision(lookup, actor.tenant_id, tool_id, row["workbench_skill_ids"], params)
    supplied = payload.get("skill_revision")
    if not isinstance(supplied, str) or not compare_digest(revision, supplied):
        raise IndependentAidpServiceError("Independent AIDP Workbench tool changed")
    return params


def _read_image_instance_params(payload: dict) -> dict:
    instance = query_tool_instances_by_id(
        agent_id=int(payload["agent_id"]),
        tool_id=int(payload["tool_id"]),
        tenant_id=str(payload["tenant_id"]),
        version_no=int(payload["version_no"]),
    )
    definitions = query_tools_by_ids([int(payload["tool_id"])])
    if not instance or not definitions or definitions[0].get("class_name") != _IMAGE_CLASS_NAME:
        raise IndependentAidpServiceError("Independent AIDP tool instance is unavailable")
    return instance.get("params") or {}


def _resolve_image_credentials(
    payload: Dict[str, Any], actor: ServicePrincipal | None = None,
) -> Tuple[str, str, str, str]:
    if "workbench" in payload:
        params = _read_workbench_image_params(payload, actor)
    elif "skill_revision" in payload:
        params = _read_skill_image_params(payload)
    else:
        params = _read_image_instance_params(payload)
    base_url = _normalize_base_url(params.get("server_url"))
    api_key = params.get("api_key")
    aidp_tenant_id = _validate_tenant_id(params.get("tenant_id") or "aidp")
    if not isinstance(api_key, str) or not api_key.strip():
        raise IndependentAidpServiceError("Independent AIDP tool credential is unavailable")
    if aidp_tenant_id != str(payload["aidp_tenant_id"]):
        raise IndependentAidpServiceError("Independent AIDP image tenant no longer matches")
    image_path = _normalize_image_path(str(payload["image_path"]), aidp_tenant_id)
    return base_url, api_key.strip(), aidp_tenant_id, image_path


async def fetch_ind_aidp_image_impl(
    image_ref: str, actor: ServicePrincipal | None = None,
) -> Tuple[bytes, str, str]:
    """Fetch an image using currently authorized credentials and return its cache policy."""
    payload = _decode_image_ref(image_ref)
    base_url, api_key, aidp_tenant_id, image_path = await run_blocking(
        "independent-aidp-image-credentials", _resolve_image_credentials, payload, actor,
        lane="control-io", owner="management",
    )
    cache_control = "no-store" if "workbench" in payload else "private, max-age=3600"
    base_parsed = urlparse(base_url)
    target_path = (
        f"/KnowledgeBase/Tenants/{quote(aidp_tenant_id, safe='')}/"
        f"KnowledgeBases/{quote(image_path, safe='/')}"
    )
    target_url = urlunparse((base_parsed.scheme, base_parsed.netloc, target_path, "", "", ""))
    try:
        async with httpx.AsyncClient(
            timeout=30.0,
            follow_redirects=False,
            trust_env=False,
            verify=False,
        ) as client:
            response = await client.get(
                target_url,
                headers={"Authorization": f"Bearer {api_key}"},
            )
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
            if not content_type.startswith("image/"):
                raise IndependentAidpServiceError("AIDP image endpoint returned non-image content")
            if len(response.content) > _MAX_IMAGE_SIZE:
                raise IndependentAidpServiceError("AIDP image exceeds the 20 MB limit")
            return response.content, content_type, cache_control
    except httpx.HTTPStatusError as exc:
        raise IndependentAidpServiceError(
            f"AIDP image endpoint returned HTTP {exc.response.status_code}"
        ) from exc
    except httpx.RequestError as exc:
        raise IndependentAidpServiceError(f"AIDP image request failed: {exc}") from exc
