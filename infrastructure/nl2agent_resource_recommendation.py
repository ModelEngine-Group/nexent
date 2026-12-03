# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Revalidate model-selected resource references against authorized catalogs."""

from typing import Any

from contracts.nl2agent_resource_tools import (
    RecommendedResource,
    RecommendResourcesOutput,
    ResourceCandidate,
)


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
