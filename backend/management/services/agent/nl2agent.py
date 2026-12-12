# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""NL2Agent draft authorization, resource recommendations and persisted completion checks."""

import logging
from typing import Any

from rapidfuzz import fuzz

from contracts.constants.environment import ENABLE_AIDP_KNOWLEDGE
from contracts.errors.exceptions import AgentDraftEditError
from contracts.tool import ToolSourceEnum
from infrastructure.nl2agent_binding_facts import (
    _bound_config_ready as _bound_config_ready,
    _collapse_whitespace,
    _normalize_skill_config as _normalize_skill_config,
    _normalize_tool_config as _normalize_tool_config,
    _parse_tool_inputs,
    verified_binding_facts,
)
from infrastructure.nl2agent_catalog import (
    _flatten_resource_text as _flatten_resource_text,
    _normalize_labels,
    build_creator_catalog,
    is_recommendable_tool,
    recommendation_catalogs,
)
from infrastructure.nl2agent_draft_validation import (
    AGENT_DRAFT_FIELD_ORDER,
    Nl2AgentCompletionError as Nl2AgentCompletionError,
    Nl2AgentDraftSaveError as Nl2AgentDraftSaveError,
    _parse_nl2agent_card_action_agent_id as _parse_nl2agent_card_action_agent_id,
    _requires_policy_clarification as _requires_policy_clarification,
    ordered_updated_fields,
    validate_draft_completion,
    validate_draft_patch,
)
from infrastructure.nl2agent_installable_catalog import (
    _redact_installation_snapshot as _redact_installation_snapshot,
    project_installable_catalog,
)
from infrastructure.nl2agent_resource_ranking import (
    MINIMUM_RESOURCE_SCORE as MINIMUM_RESOURCE_SCORE,
    _normalize_search_text as _normalize_search_text,
    _rank_resource_catalog as _rank_resource_catalog,
    _resource_similarity as _resource_similarity,
    _score_resource_requirement as _score_resource_requirement,
)
from infrastructure.nl2agent_resource_recommendation import (
    Nl2AgentResourceError as Nl2AgentResourceError,
    _recommended_resource as _recommended_resource,
    recommend_installed_resources,
    recommend_installable_resources,
)
from management.db.agent.repository import query_all_agent_info_by_tenant_id, update_agent_draft_fields
from management.db.skill.repository import get_official_package_names, query_enabled_skill_instances
from management.db.tool.repository import query_all_enabled_tool_instances, query_all_tools
from management.services.agent.authorization import require_agent_draft_edit
from management.services.knowledge_base.recommendation import load_visible_knowledge
from nexent.core.concurrency import run_blocking
from management.services.agent.nl2agent_tools import (
    AgentDraftFields,
    INSTALLED_RESOURCE_SOURCES,
    InstalledMcpToolRecommendation,
    RecommendResourcesOutput,
    ResourceCandidate,
    ResourceRequirement,
    ResourceSearchOutput,
    UNINSTALLED_RESOURCE_SOURCES,
)

logger = logging.getLogger(__name__)

MINIMUM_RECOMMENDATION_SCORE = 0.45
MAX_RECOMMENDATIONS = 5

def _is_nl2agent_recommendable_tool(name: str) -> bool:
    return is_recommendable_tool(name, enable_aidp=ENABLE_AIDP_KNOWLEDGE)


UNINSTALLED_SOURCE_PAGE_SIZE = 100
def _update_agent_draft_from_fields(
    agent_id: int,
    fields: AgentDraftFields,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    try:
        draft = require_agent_draft_edit(
            agent_id=agent_id,
            tenant_id=tenant_id,
            user_id=user_id,
        )
    except AgentDraftEditError as exc:
        raise Nl2AgentDraftSaveError(exc.code) from exc

    def name_taken(name):
        return any(
            agent.get("agent_id") != agent_id and agent.get("name") == name
            for agent in query_all_agent_info_by_tenant_id(tenant_id)
        )

    patch = validate_draft_patch(draft, fields, name_taken)
    try:
        rowcount = update_agent_draft_fields(
            agent_id=agent_id,
            tenant_id=tenant_id,
            fields=patch,
        )
    except Exception as exc:
        logger.exception("Failed to update NL2Agent AgentInfo draft")
        raise Nl2AgentDraftSaveError("draft_save_failed", retryable=True) from exc
    if rowcount != 1:
        raise Nl2AgentDraftSaveError("draft_save_failed", retryable=True)

    return {
        "status": "success",
        "agent_id": agent_id,
        "created": False,
        "updated_fields": ordered_updated_fields(fields),
    }


def save_agent_draft_fields_impl(
    agent_id: int,
    fields: AgentDraftFields,
    tenant_id: str,
    user_id: str,
) -> dict[str, Any]:
    """Partially update one existing tenant-owned AgentInfo draft."""
    return _update_agent_draft_from_fields(agent_id, fields, tenant_id, user_id)


def _build_tool_document(tool: dict[str, Any]) -> str:
    labels = " ".join(_normalize_labels(tool.get("labels")))
    return _normalize_search_text(
        " ".join(
            str(part)
            for part in (
                tool.get("name") or "",
                tool.get("origin_name") or "",
                tool.get("description") or "",
                labels,
                tool.get("usage") or "",
            )
            if part
        )
    )


def search_installed_mcp_tools_by_query(
    tenant_id: str,
    query_text: str,
    limit: int = MAX_RECOMMENDATIONS,
) -> list[InstalledMcpToolRecommendation]:
    """Return the best installed MCP tool matches for normalized query text."""

    query = _normalize_search_text(query_text)
    scored_tools: list[tuple[float, int, dict[str, Any]]] = []

    from management.services.configuration.resource_denylist import load_tool_denylist

    tools = query_all_tools(tenant_id=tenant_id)
    denylist = load_tool_denylist(tenant_id) if tools else None
    for tool in tools:
        if denylist and denylist.blocks(tool.get("name"), tool.get("tool_id")):
            continue
        if tool.get("source") != ToolSourceEnum.MCP.value:
            continue
        if tool.get("is_available") is not True:
            continue

        document = _build_tool_document(tool)
        if not document:
            continue

        score = (
            max(
                fuzz.WRatio(query, document),
                fuzz.token_set_ratio(query, document),
            )
            / 100
        )
        if score < MINIMUM_RECOMMENDATION_SCORE:
            continue

        tool_id = int(tool["tool_id"])
        scored_tools.append((score, tool_id, tool))

    scored_tools.sort(key=lambda item: (-item[0], item[1]))
    result_limit = max(0, min(limit, MAX_RECOMMENDATIONS))

    return [
        InstalledMcpToolRecommendation(
            tool_id=tool_id,
            name=str(tool.get("name") or ""),
            origin_name=(
                str(tool["origin_name"])
                if tool.get("origin_name") is not None
                else None
            ),
            description=_collapse_whitespace(
                str(tool.get("description") or "")
            ),
            usage=str(tool.get("usage") or ""),
            labels=_normalize_labels(tool.get("labels")),
            inputs=_parse_tool_inputs(tool.get("inputs")),
            score=round(score, 4),
        )
        for score, tool_id, tool in scored_tools[:result_limit]
    ]


async def _load_installed_resource_catalog(
    *,
    tenant_id: str,
    user_id: str,
) -> list[dict[str, Any]]:
    from management.services.skill.service import SkillService
    from management.services.tool.configuration import list_all_tools
    from management.services.mcp.service import list_visible_mcp_records

    if not tenant_id or not user_id:
        raise ValueError("Resource discovery requires an authenticated identity")
    tools = await list_all_tools(tenant_id=tenant_id)
    visible_mcp_names = set()
    if any(tool.get("source") == ToolSourceEnum.MCP.value and tool.get("is_available") is True
           for tool in tools):
        records, _ = await run_blocking(
            "nl2agent-visible-tool-services", list_visible_mcp_records, tenant_id, user_id,
            strict=True, lane="control-io", owner=__name__,
        )
        visible_mcp_names = {record["mcp_name"] for record in records
                             if record.get("enabled") is True and record.get("mcp_name")}
    from infrastructure.official_skill_packages import installed_manifest_exists

    service = SkillService(tenant_id=tenant_id)
    skills = service.list_visible_skills(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    from management.services.configuration.resource_denylist import load_tool_denylist

    skill_policy = load_tool_denylist(tenant_id) if skills else None
    scoped = [skill["skill_id"] for skill in skills if skill.get("config_source") == "tool"]
    if scoped:
        package_names = get_official_package_names(tenant_id, scoped)
        root = service._local_skills_dir(tenant_id)
        skills = [{**skill, "official_manifest_available": installed_manifest_exists(root, skill["name"]),
                   "official_package": {"name": package_names.get(skill["skill_id"])}}
                  if skill.get("config_source") == "tool" else skill for skill in skills]
    return build_creator_catalog(
        tools, skills, visible_mcp_names, policy=skill_policy, enable_aidp=ENABLE_AIDP_KNOWLEDGE,
    )


async def search_installed_resources_impl(
    *,
    requirements: list[ResourceRequirement],
    tenant_id: str,
    user_id: str,
) -> ResourceSearchOutput:
    """Search and rank installed resources visible to the current user."""

    catalog = await _load_installed_resource_catalog(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    return _rank_resource_catalog(
        requirements=requirements,
        catalog=recommendation_catalogs(catalog, [], tenant_id=tenant_id)[0],
    )


async def _load_internal_uninstalled_resource_catalog(
    *,
    tenant_id: str,
    user_id: str,
) -> list[dict[str, Any]]:
    from management.services.repository.mcp.service import list_community_mcp_services
    from management.services.skill.skill_repository import (
        list_skill_repository_listings_impl,
    )
    from management.services.skill.transfer import get_official_skills_with_status

    if not tenant_id or not user_id:
        raise ValueError("Resource discovery requires an authenticated identity")
    official_skills = get_official_skills_with_status(tenant_id=tenant_id, include_dependency=True)

    repository_items: list[dict[str, Any]] = []
    page = 1
    while True:
        result = await run_blocking(
            "nl2agent-skill-repository-page",
            list_skill_repository_listings_impl,
            tenant_id,
            user_id=user_id,
            status="shared",
            page=page,
            page_size=UNINSTALLED_SOURCE_PAGE_SIZE,
            lane="control-io",
            owner="management.services.agent.nl2agent",
        )
        items = result["items"]
        if not isinstance(items, list):
            raise ValueError("Invalid Skill repository page")
        repository_items.extend(
            item for item in items if isinstance(item, dict)
        )
        if page >= result["pagination"]["total_pages"]:
            break
        page += 1

    community_items: list[dict[str, Any]] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    while True:
        result = await list_community_mcp_services(
            tenant_id=tenant_id,
            user_id=user_id,
            strict_permissions=True,
            cursor=cursor,
            limit=UNINSTALLED_SOURCE_PAGE_SIZE,
        )
        items = result["items"]
        if not isinstance(items, list):
            raise ValueError("Invalid MCP repository page")
        community_items.extend(item for item in items if isinstance(item, dict))
        next_cursor = result.get("nextCursor")
        if next_cursor is None:
            break
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
            raise ValueError("Invalid or repeated MCP repository cursor")
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    from management.services.configuration.resource_denylist import (
        filter_uninstalled_resources,
    )

    catalog = project_installable_catalog(official_skills, repository_items, community_items)
    return filter_uninstalled_resources(catalog, tenant_id)


async def search_uninstalled_resources_impl(
    *,
    requirements: list[ResourceRequirement],
    exclude_refs: list[str],
    tenant_id: str,
    user_id: str,
) -> ResourceSearchOutput:
    """Search and rank tenant-visible installable resources."""

    catalog = await _load_internal_uninstalled_resource_catalog(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    if any((item.get("declared_tool_name") or item.get("declared_tool_names")) for item in catalog):
        installed = await _load_installed_resource_catalog(tenant_id=tenant_id, user_id=user_id)
        _, catalog = recommendation_catalogs(installed, catalog, tenant_id=tenant_id)
    excluded = set(exclude_refs)
    return _rank_resource_catalog(
        requirements=requirements,
        catalog=[
            item for item in catalog if item["candidate_ref"] not in excluded
        ],
    )


async def recommend_uninstalled_resources_impl(
    *,
    candidates: list[ResourceCandidate],
    recommended_refs: list[str],
    tenant_id: str,
    user_id: str,
) -> RecommendResourcesOutput:
    """Resolve installable candidates against their current source records."""

    internal_catalog = await _load_internal_uninstalled_resource_catalog(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    if any((item.get("declared_tool_name") or item.get("declared_tool_names")) for item in internal_catalog):
        installed = await _load_installed_resource_catalog(tenant_id=tenant_id, user_id=user_id)
        _, internal_catalog = recommendation_catalogs(installed, internal_catalog, tenant_id=tenant_id)
    return recommend_installable_resources(internal_catalog, candidates, recommended_refs)


async def recommend_installed_resources_impl(
    *,
    agent_id: int,
    candidates: list[ResourceCandidate],
    recommended_refs: list[str],
    tenant_id: str,
    user_id: str,
    include_knowledge_recommendations: bool = True,
    catalog: list[dict[str, Any]] | None = None,
    binding_facts: dict[str, dict[str, Any]] | None = None,
) -> RecommendResourcesOutput:
    """Resolve model-selected refs into current tenant-owned card data."""

    # Internal callers may supply the catalog just authorized in their current stage.
    if catalog is None:
        catalog = await _load_installed_resource_catalog(
            tenant_id=tenant_id,
            user_id=user_id,
        )
        catalog = recommendation_catalogs(catalog, [], tenant_id=tenant_id)[0]
    bound_instances = query_all_enabled_tool_instances(
        agent_id=agent_id, tenant_id=tenant_id, version_no=0
    )
    bound_skill_params = {}
    shared_bound_skill_refs = set()
    selected_skill_tools = {}
    if any(item.resource_type == "skill" for item in candidates):
        skill_instances = query_enabled_skill_instances(agent_id=agent_id, tenant_id=tenant_id, version_no=0)
        bound_skill_params = {f"skill:{row['skill_id']}": row.get("config_values") for row in skill_instances}
        shared_bound_skill_refs = {f"skill:{row['skill_id']}" for row in skill_instances
                                   if row.get("uses_shared_tool_config")}
        selected_skill_tools = {f"skill:{row['skill_id']}": row["selected_tool_ids"] for row in skill_instances
                                if row.get("selected_tool_ids")}
    async def load_knowledge(tool_name):
        return await run_blocking(
            "nl2agent-visible-knowledge", load_visible_knowledge, tool_name,
            user_id=user_id, tenant_id=tenant_id, lane="control-io", owner="management",
        )

    async def draft_description():
        draft = require_agent_draft_edit(agent_id=agent_id, tenant_id=tenant_id, user_id=user_id)
        return str(draft.get("description") or "")

    return await recommend_installed_resources(
        catalog=catalog, candidates=candidates, recommended_refs=recommended_refs,
        bound_instances=bound_instances, bound_skill_params=bound_skill_params,
        load_knowledge=load_knowledge if include_knowledge_recommendations else None,
        draft_description=draft_description, binding_facts=binding_facts,
        shared_bound_skill_refs=shared_bound_skill_refs,
        selected_skill_tools=selected_skill_tools,
    )


async def recommend_resources_impl(
    *,
    agent_id: int,
    candidates: list[ResourceCandidate],
    recommended_refs: list[str],
    tenant_id: str,
    user_id: str,
) -> RecommendResourcesOutput:
    """Dispatch a homogeneous candidate set to its trusted source resolver."""

    sources = {candidate.source for candidate in candidates}
    if sources and sources.issubset(INSTALLED_RESOURCE_SOURCES):
        catalog = await _load_installed_resource_catalog(tenant_id=tenant_id, user_id=user_id)
        catalog = recommendation_catalogs(catalog, [], tenant_id=tenant_id)[0]
        return await recommend_installed_resources_impl(
            catalog=catalog,
            agent_id=agent_id,
            candidates=candidates,
            recommended_refs=recommended_refs,
            tenant_id=tenant_id,
            user_id=user_id,
        )
    if sources and sources.issubset(UNINSTALLED_RESOURCE_SOURCES):
        return await recommend_uninstalled_resources_impl(
            candidates=candidates,
            recommended_refs=recommended_refs,
            tenant_id=tenant_id,
            user_id=user_id,
        )
    raise Nl2AgentResourceError("invalid_candidates")


async def _load_verified_nl2agent_state(
    *,
    agent_id: int,
    tenant_id: str,
    user_id: str,
    include_binding_revision: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]] | tuple[dict[str, Any], list[dict[str, Any]], str]:
    draft = require_agent_draft_edit(
        agent_id=agent_id,
        tenant_id=tenant_id,
        user_id=user_id,
    )
    catalog = await _load_installed_resource_catalog(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    tools = query_all_enabled_tool_instances(
        agent_id=agent_id,
        tenant_id=tenant_id,
        version_no=0,
    )
    skills = query_enabled_skill_instances(
        agent_id=agent_id,
        tenant_id=tenant_id,
        version_no=0,
    )
    facts = verified_binding_facts(catalog, tools, skills, config_ready=_bound_config_ready)
    if include_binding_revision:
        from services.nl2agent_prompt_service import binding_revision

        return draft, facts, binding_revision(facts, tools, skills)
    return draft, facts


async def read_generation_state(
    *,
    agent_id: int,
    tenant_id: str,
    user_id: str,
    include_bindings: bool = True,
    include_binding_revision: bool = False,
) -> dict:
    if include_bindings:
        if include_binding_revision:
            draft, facts, bindings = await _load_verified_nl2agent_state(
                agent_id=agent_id, tenant_id=tenant_id, user_id=user_id,
                include_binding_revision=True,
            )
        else:
            draft, facts = await _load_verified_nl2agent_state(
                agent_id=agent_id, tenant_id=tenant_id, user_id=user_id,
            )
    else:
        draft = require_agent_draft_edit(agent_id=agent_id, tenant_id=tenant_id, user_id=user_id)
        facts = None
    return {
        "type": "nl2agent_verified_state",
        "agent_id": agent_id,
        "draft_fields": (
            {
                field_name: (
                    draft.get(field_name) is True
                    if field_name == "enable_protocol_repair_retry"
                    else draft.get(field_name)
                )
                for field_name in AGENT_DRAFT_FIELD_ORDER
                if field_name == "enable_protocol_repair_retry" or draft.get(field_name) is not None
            }
            if isinstance(draft, dict)
            else {}
        ),
        **({"bound_resources": facts} if facts is not None else {}),
        **({"binding_revision": bindings} if include_bindings and include_binding_revision else {}),
    }


async def validate_agent_generation_complete_impl(
    *,
    agent_id: int,
    tenant_id: str,
    user_id: str,
) -> None:
    """Verify the final NL2Agent fields directly from persisted database state."""

    draft = require_agent_draft_edit(
        agent_id=agent_id,
        tenant_id=tenant_id,
        user_id=user_id,
    )
    validate_draft_completion(draft)
