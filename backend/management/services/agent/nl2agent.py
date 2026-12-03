# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""NL2Agent draft authorization, resource recommendations and persisted completion checks."""

import json
import logging
import unicodedata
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
)
from infrastructure.nl2agent_draft_validation import (
    AGENT_DRAFT_FIELD_ORDER,
    Nl2AgentCompletionError as Nl2AgentCompletionError,
    Nl2AgentDraftSaveError as Nl2AgentDraftSaveError,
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
    _recommended_resource,
    recommend_installable_resources,
)
from management.db.agent.repository import query_all_agent_info_by_tenant_id, update_agent_draft_fields
from management.db.skill.repository import query_enabled_skill_instances
from management.db.tool.repository import query_all_enabled_tool_instances, query_all_tools
from management.services.agent.authorization import require_agent_draft_edit
from management.services.knowledge_base.recommendation import (
    MANAGED_KNOWLEDGE_NAMES, load_visible_knowledge, merge_selection, rank_knowledge, selection_values,
)
from nexent.core.concurrency import run_blocking
from management.services.agent.nl2agent_tools import (
    AgentDraftFields,
    INSTALLED_RESOURCE_SOURCES,
    InstalledMcpToolRecommendation,
    KnowledgeBaseRecommendation,
    RecommendResourcesOutput,
    RecommendedResource,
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
    skills = SkillService(tenant_id=tenant_id).list_visible_skills(
        tenant_id=tenant_id,
        user_id=user_id,
    )
    from management.services.configuration.resource_denylist import load_tool_denylist

    skill_policy = load_tool_denylist(tenant_id) if skills else None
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
        catalog=catalog,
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
    official_skills = get_official_skills_with_status(tenant_id=tenant_id)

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

    from management.services.configuration.resource_denylist import filter_uninstalled_resources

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
    by_ref = {item["candidate_ref"]: item for item in catalog}
    bound_instances = query_all_enabled_tool_instances(
        agent_id=agent_id, tenant_id=tenant_id, version_no=0
    )
    bound_tool_params = {
        f"tool:{instance['tool_id']}": instance.get("params")
        for instance in bound_instances
        if isinstance(instance.get("tool_id"), int)
    }
    bound_skill_params = {}
    if binding_facts is not None and any(item.resource_type == "skill" for item in candidates):
        bound_skill_params = {
            f"skill:{instance['skill_id']}": instance.get("config_values")
            for instance in query_enabled_skill_instances(agent_id=agent_id, tenant_id=tenant_id, version_no=0)
        }
    knowledge_catalogs: dict[str, list[dict]] = {}
    recommended = set(recommended_refs)
    resources: list[RecommendedResource] = []
    for supplied in candidates:
        actual = by_ref.get(supplied.candidate_ref)
        if actual is None:
            raise Nl2AgentResourceError("resource_not_visible")
        resource = _recommended_resource(
            actual=actual,
            supplied=supplied,
            recommended_refs=recommended,
            is_bound=(supplied.candidate_ref in bound_tool_params and (
                include_knowledge_recommendations
                or _bound_config_ready(actual, bound_tool_params[supplied.candidate_ref])
            )),
        )
        tool_name = next(
            (
                name
                for name in actual.get("names", [actual["name"]])
                if name in MANAGED_KNOWLEDGE_NAMES
            ),
            None,
        )
        if include_knowledge_recommendations and actual["resource_type"] == "tool" and tool_name:
            try:
                if tool_name not in knowledge_catalogs:
                    knowledge_catalogs[tool_name] = await run_blocking(
                        "nl2agent-visible-knowledge",
                        load_visible_knowledge,
                        tool_name,
                        user_id=user_id,
                        tenant_id=tenant_id,
                        lane="control-io",
                        owner="management",
                    )
                range_name = "kds_list" if tool_name == "aidp_search" else "index_names"
                current_params = {}
                bound_values = []
                for instance in bound_instances:
                    bound_actual = by_ref.get(f"tool:{instance.get('tool_id')}", {})
                    if tool_name not in bound_actual.get(
                        "names", [bound_actual.get("name")]
                    ):
                        continue
                    params = (
                        instance.get("params")
                        if isinstance(instance.get("params"), dict)
                        else {}
                    )
                    current_params.update(params)
                    bound_values.extend(selection_values(params.get(range_name)))
                bound_values = list(dict.fromkeys(bound_values))
                resource.knowledge_bound_values = bound_values
                queries = supplied.knowledge_queries
                if not queries:
                    draft = require_agent_draft_edit(
                        agent_id=agent_id, tenant_id=tenant_id, user_id=user_id
                    )
                    queries = [str(draft.get("description") or "")]
                suggestions = rank_knowledge(
                    knowledge_catalogs[tool_name],
                    queries,
                    bound_values,
                    tool_name=tool_name,
                    multimodal=current_params.get("multimodal"),
                )
                resource.knowledge_recommendations = [
                    KnowledgeBaseRecommendation(**item) for item in suggestions
                ]
                base_config = [
                    {
                        **param,
                        **(
                            {"value": current_params[param["name"]]}
                            if param["name"] in current_params
                            else {}
                        ),
                    }
                    for param in resource.config
                ]
                resource.config = merge_selection(
                    base_config,
                    tool_name,
                    list(
                        dict.fromkeys(
                            [
                                *bound_values,
                                *(item["binding_value"] for item in suggestions),
                            ]
                        )
                    ),
                )
                if suggestions or not bound_values:
                    resource.is_bound = False
            except Exception as exc:
                logger.warning(
                    "NL2Agent knowledge recommendation failed: %s", type(exc).__name__
                )
                raise Nl2AgentResourceError(
                    "knowledge_search_failed", retryable=True
                ) from exc
        if binding_facts is not None:
            saved_params = bound_skill_params if actual["resource_type"] == "skill" else bound_tool_params
            exists = supplied.candidate_ref in saved_params
            ready = exists and _bound_config_ready(actual, saved_params[supplied.candidate_ref])
            binding_facts[supplied.candidate_ref] = {
                "is_bound": exists, "readiness": "ready" if ready else "not_ready" if exists else "unbound",
            }
        resources.append(resource)
    return RecommendResourcesOutput(resources=resources)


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
        return await recommend_installed_resources_impl(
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


def _parse_nl2agent_card_action_agent_id(query: str) -> int | None:
    """Return the required Agent ID from a structured NL2Agent action."""

    try:
        action = json.loads(query)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(action, dict) or action.get("type") != "nl2agent_card_action":
        return None
    agent_id = action.get("agent_id")
    if not isinstance(agent_id, int) or isinstance(agent_id, bool) or agent_id <= 0:
        raise Nl2AgentDraftSaveError("agent_context_mismatch")
    return agent_id


def _requires_policy_clarification(query: str) -> bool:
    """Prevent an unspecified retry request from authorizing a policy write."""
    try:
        action = json.loads(query)
    except (TypeError, json.JSONDecodeError):
        action = None
    if isinstance(action, dict) and action.get("type") == "nl2agent_card_action":
        return False
    normalized = unicodedata.normalize("NFKC", query).casefold()
    mentions_retry = "重试" in normalized or "retry" in normalized or "retries" in normalized
    names_policy = any(term in normalized for term in (
        "协议", "protocol", "静默修复", "silent repair", "enable_protocol_repair_retry",
    ))
    return mentions_retry and not names_policy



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
