# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Revalidate model-selected resource references against authorized catalogs."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from contracts.constants.constants import (
    MANAGED_KNOWLEDGE_TOOL_NAMES as MANAGED_KNOWLEDGE_NAMES,
)
from contracts.nl2agent_resource_tools import (
    KnowledgeBaseRecommendation,
    RecommendedResource,
    RecommendResourcesOutput,
    ResourceCandidate,
)

from infrastructure.nl2agent_binding_facts import _bound_config_ready, selection_values
from infrastructure.nl2agent_knowledge_ranking import merge_selection, rank_knowledge
from infrastructure.official_email_skill import ready_email_tool_refs

logger = logging.getLogger(__name__)


class Nl2AgentResourceError(Exception):
    """Stable resource workflow error consumed by the MCP boundary."""

    def __init__(self, code: str, retryable: bool = False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


def _verified_resource_candidate(
    actual: dict[str, Any],
    supplied: ResourceCandidate,
) -> ResourceCandidate:
    if (
        supplied.resource_type != actual["resource_type"]
        or supplied.source != actual["source"]
    ):
        raise Nl2AgentResourceError("invalid_candidates")
    return ResourceCandidate(
        candidate_ref=actual["candidate_ref"],
        resource_type=actual["resource_type"],
        source=actual["source"],
        name=actual["name"],
        description=actual["description"],
        requirement_ids=supplied.requirement_ids,
        score=supplied.score,
        knowledge_queries=supplied.knowledge_queries,
        email_operations=[name for name in supplied.email_operations if name in actual.get("email_tool_refs", {})],
    )


def _recommended_resource(
    *,
    actual: dict[str, Any],
    supplied: ResourceCandidate,
    recommended_refs: set[str],
    is_bound: bool = False,
) -> RecommendedResource:
    return RecommendedResource(
        candidate=_verified_resource_candidate(actual, supplied),
        recommendation=(
            "recommended"
            if supplied.candidate_ref in recommended_refs
            else "optional"
        ),
        is_bound=is_bound,
        form_kind=actual.get("form_kind") or (
            "TOOL_CONFIG"
            if actual["resource_type"] == "tool"
            else "SKILL_CONFIG"
        ),
        config=actual["config"],
        installation_options=actual.get("installation_options") or [],
        default_option_id=actual.get("default_option_id"),
    )


def recommend_installable_resources(
    internal_catalog: list[dict[str, Any]],
    candidates: list[ResourceCandidate],
    recommended_refs: list[str],
) -> RecommendResourcesOutput:
    """Resolve installable candidates against their current source records."""
    by_ref = {item["candidate_ref"]: item for item in internal_catalog}
    recommended = set(recommended_refs)
    resources: list[RecommendedResource] = []
    for supplied in candidates:
        actual = by_ref.get(supplied.candidate_ref)
        if actual is None:
            raise Nl2AgentResourceError("resource_not_visible")
        resources.append(_recommended_resource(
            actual=actual,
            supplied=supplied,
            recommended_refs=recommended,
        ))
    return RecommendResourcesOutput(resources=resources)


async def recommend_installed_resources(
    *,
    catalog: list[dict[str, Any]],
    candidates: list[ResourceCandidate],
    recommended_refs: list[str],
    bound_instances: list[dict],
    bound_skill_params: dict[str, Any],
    load_knowledge: Callable[[str], Awaitable[list[dict]]] | None,
    draft_description: Callable[[], Awaitable[str]],
    binding_facts: dict[str, dict[str, Any]] | None = None,
    shared_bound_skill_refs: set[str] = frozenset(),
    selected_skill_tools: dict[str, list[int]] | None = None,
) -> RecommendResourcesOutput:
    """Resolve authorized installed resources and enrich knowledge tool cards."""
    by_ref = {item["candidate_ref"]: item for item in catalog}
    bound_tool_params = {
        f"tool:{instance['tool_id']}": instance.get("params")
        for instance in bound_instances
        if isinstance(instance.get("tool_id"), int)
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
                load_knowledge is not None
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
        if load_knowledge is not None and actual["resource_type"] == "tool" and tool_name:
            try:
                if tool_name not in knowledge_catalogs:
                    knowledge_catalogs[tool_name] = await load_knowledge(tool_name)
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
                    queries = [await draft_description()]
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
            pair = actual.get("paired_tool_ref")
            if email := actual.get("email_tool_refs"):
                ready_refs = ready_email_tool_refs(
                    actual, bound_tool_params, (selected_skill_tools or {}).get(supplied.candidate_ref),
                )
                expected = {email[name] for name in supplied.email_operations if name in email}
                ready = (exists and bool(ready_refs) and expected.issubset(ready_refs)
                         and len(expected) == len(supplied.email_operations))
                resource.is_bound = ready
            elif pair:
                ready = (supplied.candidate_ref in shared_bound_skill_refs and pair in bound_tool_params
                         and _bound_config_ready(actual, bound_tool_params[pair]))
            else:
                ready = exists and _bound_config_ready(actual, saved_params[supplied.candidate_ref])
            if ready and pair:
                resource.is_bound = True
            binding_facts[supplied.candidate_ref] = {
                "is_bound": ready if email else exists,
                "readiness": "ready" if ready else "not_ready" if exists else "unbound",
            }
        resources.append(resource)
    return RecommendResourcesOutput(resources=resources)
