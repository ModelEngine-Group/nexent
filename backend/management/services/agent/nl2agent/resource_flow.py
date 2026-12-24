# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Search, verify and confirm the resources used by a single NL2Agent draft."""

import hashlib
from uuid import uuid4

from nexent.core.concurrency import run_blocking

from contracts.nl2agent.resources import (
    MAX_REQUIREMENTS,
    ResourceCardAction,
    ResourceInstallationRequest,
    ResourceInstallationAttemptRequest,
    ResourceLinkRequest,
)
from management.services.agent.nl2agent import drafts as legacy
from management.services.model import runtime_api
from tools.nl2agent.resources import flow
from infrastructure.redis.nl2agent_state import (
    ResourceScope,
    ResourceState,
    ResourceStateError,
    require_current_card,
)
from contracts.nl2agent.resource_tools import ResourceCandidate


async def _installed(scope):
    return await legacy._load_installed_resource_catalog(tenant_id=scope.tenant_id, user_id=scope.user_id)


async def _installable(scope):
    return await legacy._load_internal_uninstalled_resource_catalog(tenant_id=scope.tenant_id, user_id=scope.user_id)


async def _recommend_installed(scope, candidates, recommended_refs, catalog, binding_facts):
    return await legacy.recommend_installed_resources_impl(
        agent_id=scope.agent_id, candidates=candidates, recommended_refs=recommended_refs,
        tenant_id=scope.tenant_id, user_id=scope.user_id, include_knowledge_recommendations=False,
        catalog=catalog, binding_facts=binding_facts,
    )


def _sources() -> flow.ResourceSources:
    return flow.ResourceSources(
        runtime_api.ResourceEmbeddings, _installed, _installable,
        _repository_mcp_installation_status, _recommend_installed, _bound_refs,
    )


async def _authorized_batch_result(scope, state, *, catalogs=None):
    return await flow._authorized_batch_result(scope, state, catalogs=catalogs, sources=_sources())


async def discover(scope, requirements, purpose, search_queries=None):
    return await flow.discover(scope, requirements, purpose, search_queries, sources=_sources())


async def verify(scope, batch_id, checks):
    return await flow.verify(scope, batch_id, checks, sources=_sources())


async def show_card(scope):
    return await flow.show_card(scope, sources=_sources())


async def _visible_repository_mcps(scope: ResourceScope, refs: set[str]) -> dict[str, list[dict]]:
    if not refs:
        return {}

    from management.services.mcp.service import list_visible_mcp_records

    records, _ = await run_blocking(
        "nl2agent-visible-mcps", list_visible_mcp_records, scope.tenant_id, scope.user_id,
        lane="control-io", owner="management.services.agent.nl2agent.resource_flow",
    )
    matched = {}
    for record in records:
        ref = f'tenant_mcp_repository:{record.get("market_id")}'
        if ref in refs:
            matched.setdefault(ref, []).append(record)
    return matched


async def _repository_mcp_installation_status(scope: ResourceScope, candidates: list[dict]) -> dict[str, str]:
    refs = {candidate["candidate_ref"] for candidate in candidates if candidate["source"] == "TENANT_MCP_REPOSITORY"}
    records = await _visible_repository_mcps(scope, refs)
    return {
        ref: "installed" if any(record.get("enabled") for record in group) else "disabled"
        for ref, group in records.items()
    }


async def _repository_tools_to_recheck(scope, state, edits):
    return await flow.repository_tools_to_recheck(
        scope, state, edits, visible_mcps=_visible_repository_mcps, installed=_installed,
    )


async def _bound_refs(scope):
    from tools.nl2agent.binding_facts import verified_binding_refs

    _, bound = await legacy._load_verified_nl2agent_state(
        agent_id=scope.agent_id, tenant_id=scope.tenant_id, user_id=scope.user_id,
    )
    return verified_binding_refs(bound)


async def apply_card_action(
    scope: ResourceScope, subtype: str, action: str, data: ResourceCardAction, *, resume_confirmation: bool = False,
    validate_only: bool = False,
) -> dict:
    return await flow.apply_card_action(
        scope, subtype, action, data, resume_confirmation=resume_confirmation, validate_only=validate_only,
        authorized_batch=_authorized_batch_result, repository_rechecks=_repository_tools_to_recheck, bound_refs=_bound_refs,
        continue_requirements=_continue_confirmed_requirements,
    )


async def _continue_confirmed_requirements(scope: ResourceScope, state: ResourceState, action: str) -> dict:
    return await flow.continue_confirmed_requirements(scope, state, action, card_for_scope=show_card)


def _installable_candidate(state: ResourceState, requirement_id: str, candidate_ref: str) -> dict:
    for row in flow.coverage_rows(state):
        if row["requirement_id"] != requirement_id:
            continue
        for candidate in row["installable_resources"]:
            if candidate["candidate_ref"] == candidate_ref:
                return candidate
    raise ResourceStateError("resource_not_available_for_installation")


async def installation_details(scope: ResourceScope, request: ResourceInstallationRequest) -> dict:
    state = require_current_card(await flow.read_resource_state(scope), scope, "requirement_resources", request)
    if state["purpose"] == "recommend":
        raise ResourceStateError("invalid_resource_action")
    candidate = _installable_candidate(state, request.requirement_id, request.candidate_ref)
    statuses = await _repository_mcp_installation_status(scope, [candidate])
    if status := statuses.get(request.candidate_ref):
        return {"subtype": "suggested_resource_installation", "agent_id": scope.agent_id,
                "resources": [], "installation_status": status}
    result = await legacy.recommend_uninstalled_resources_impl(
        candidates=[ResourceCandidate(
            candidate_ref=candidate["candidate_ref"], resource_type=candidate["resource_type"],
            source=candidate["source"], name=candidate["name"], description=candidate["description"],
            requirement_ids=[request.requirement_id], score=candidate["retrieval_score"],
        )],
        recommended_refs=[request.candidate_ref],
        tenant_id=scope.tenant_id, user_id=scope.user_id,
    )
    return {"subtype": "suggested_resource_installation", "agent_id": scope.agent_id,
            "resources": [resource.model_dump(mode="json") for resource in result.resources]}


def _lookup_installation(scope: ResourceScope, candidate: dict, target_name: str) -> dict | None:
    source = candidate["source"]
    if source == "NEXENT_OFFICIAL_SKILL":
        from management.services.skill.transfer import get_official_skills_with_status

        for row in get_official_skills_with_status(tenant_id=scope.tenant_id):
            if row.get("name") == target_name and row.get("status") == "installed" and row.get("skill_id"):
                return {"resource_type": "skill", "resource_id": row["skill_id"]}
        return None
    if source == "TENANT_SKILL_REPOSITORY":
        from management.db.skill.repository import get_skill_by_name

        row = get_skill_by_name(target_name, scope.tenant_id)
        if row is None:
            return None
        if row.get("source") == "repository" and row.get("created_by") == scope.user_id:
            return {"resource_type": "skill", "resource_id": row["skill_id"]}
    else:
        from management.db.mcp.remote import get_mcp_records_by_tenant

        rows = get_mcp_records_by_tenant(scope.tenant_id)
        row = next((item for item in rows if item.get("mcp_name") == target_name), None)
        if row is None:
            return None
        market_id = int(candidate["candidate_ref"].split(":", 1)[1])
        if row.get("market_id") == market_id and row.get("created_by") == scope.user_id:
            return {"resource_type": "mcp_server", "resource_id": row["mcp_id"]}
    raise ResourceStateError("installation_name_conflict")


async def installation_attempt(scope: ResourceScope, request: ResourceInstallationAttemptRequest) -> dict:
    """Only the first authorized claim can start a write. Recovery is read-only."""

    state = require_current_card(await flow.read_resource_state(scope), scope, "requirement_resources", request)
    candidate = _installable_candidate(state, request.requirement_id, request.candidate_ref)
    key = request.candidate_ref
    previous = state.get("installation_attempts", {}).get(key)
    if previous is None and request.operation != "claim":
        return {"status": "not_started"}
    if previous:
        target_name = previous["target_name"]
    elif candidate["source"] == "NEXENT_OFFICIAL_SKILL":
        target_name = candidate["name"]
    else:
        suffix = hashlib.sha256(f"{scope.key}:{key}".encode()).hexdigest()[:12]
        target_name = request.target_name or f"nl2a-{suffix}"
    result = await run_blocking(
        "nl2agent-installation-lookup", _lookup_installation, scope, candidate, target_name,
        lane="control-io", owner="management.services.agent.nl2agent.resource_flow",
    )
    from infrastructure.official_skill_packages import OFFICIAL_TOOL_PACKAGES

    scoped_official = candidate["source"] == "NEXENT_OFFICIAL_SKILL" and candidate["name"] in OFFICIAL_TOOL_PACKAGES
    if result:
        if scoped_official:
            ref = f"skill:{result['resource_id']}"
            if not any(item["candidate_ref"] == ref for item in await _installed(scope)):
                raise ResourceStateError("installed_resource_not_visible", retryable=True)
        if previous is None and candidate["source"] != "NEXENT_OFFICIAL_SKILL" and request.target_name:
            raise ResourceStateError("installation_name_conflict")
        return {"status": "installed", **result}
    if previous and request.operation != "release":
        return {"status": "pending", "target_name": target_name}
    if scoped_official and request.operation == "claim":
        await _authorized_batch_result(scope, state)
    claim_id = uuid4().hex

    def reserve(current):
        current = require_current_card(current, scope, "requirement_resources", request)
        attempts = dict(current.get("installation_attempts", {}))
        existing = attempts.get(key)
        if request.operation == "release":
            if existing and existing["attempt_id"] == request.attempt_id:
                attempts.pop(key)
        elif existing is None:
            attempts[key] = {"target_name": target_name, "attempt_id": claim_id}
        return {**current, "installation_attempts": attempts}

    updated = await flow.update_resource_state(scope, reserve)
    attempt = updated["installation_attempts"].get(key)
    if attempt is None:
        return {"status": "not_started"}
    if attempt["attempt_id"] != claim_id:
        return {"status": "pending", "target_name": attempt["target_name"]}
    return {"status": "claimed", **attempt}


async def link_installed_resource(scope: ResourceScope, request: ResourceLinkRequest) -> None:

    def validate_target(current):
        subtype = (current.get("card") or {}).get("subtype") if current else None
        if subtype != "requirement_resources":
            raise ResourceStateError("resource_card_stale")
        current = require_current_card(current, scope, subtype, request)
        if current["purpose"] == "recommend":
            raise ResourceStateError("invalid_resource_action")
        if request.requirement_id is not None and request.requirement_id not in current["requirements"]:
            raise ResourceStateError("unknown_requirement")
        if request.candidate_ref is not None:
            candidate = _installable_candidate(current, request.requirement_id, request.candidate_ref)
            if candidate["resource_type"] != request.resource_type:
                raise ResourceStateError("invalid_resource_link")
        return current

    state = validate_target(await flow.read_resource_state(scope))
    if request.candidate_ref is not None:
        candidate = _installable_candidate(state, request.requirement_id, request.candidate_ref)
        attempt = state.get("installation_attempts", {}).get(request.candidate_ref)
        target_name = attempt["target_name"] if attempt else candidate["name"]
        if attempt is None and candidate["source"] != "NEXENT_OFFICIAL_SKILL":
            raise ResourceStateError("invalid_resource_link")
        actual = await run_blocking(
            "nl2agent-linked-installation", _lookup_installation, scope, candidate, target_name,
            lane="control-io", owner="management.services.agent.nl2agent.resource_flow",
        )
        if actual is None:
            raise ResourceStateError("installed_resource_not_visible", retryable=True)
        if actual["resource_id"] != request.resource_id:
            raise ResourceStateError("invalid_resource_link")
    installed = await legacy._load_installed_resource_catalog(tenant_id=scope.tenant_id, user_id=scope.user_id)
    if request.resource_type == "mcp_server":
        from management.db.mcp.remote import get_mcp_record_by_id_and_tenant

        mcp = await run_blocking(
            "nl2agent-linked-mcp", get_mcp_record_by_id_and_tenant, request.resource_id, scope.tenant_id,
            lane="control-io", owner="management.services.agent.nl2agent.resource_flow",
        )
        service_name = mcp.get("mcp_name") if (
            mcp and mcp.get("created_by") == scope.user_id
            and (not request.user_confirmed or mcp.get("enabled") is True)
        ) else None
        linked = [
            item["candidate_ref"] for item in installed
            if service_name and item["source"] == "MCP_TOOL" and item.get("mcp_service_name") == service_name
        ]
        config = mcp.get("config_json") if service_name else None
        if isinstance(config, dict) and "openapi" in config:
            from management.db.tool.outer_api import query_available_openapi_services

            services = await run_blocking(
                "nl2agent-openapi-services", query_available_openapi_services, scope.tenant_id,
                lane="control-io", owner="management.services.agent.nl2agent.resource_flow",
            )
            namespace = f"{service_name}_"
            other_namespaces = tuple(f"{row['mcp_service_name']}_" for row in services
                                     if str(row["mcp_service_name"]).startswith(namespace))
            for item in installed:
                if item["source"] == "MCP_TOOL" and item.get("mcp_service_name") == "outer-apis":
                    origin = item["names"][-1]
                    if origin.startswith(namespace) and not origin.startswith(other_namespaces):
                        linked.append(item["candidate_ref"])
    else:
        ref = f"{request.resource_type}:{request.resource_id}"
        linked = [ref] if any(item["candidate_ref"] == ref for item in installed) else []
    if not linked:
        raise ResourceStateError("installed_resource_not_visible", retryable=True)

    def store(current):
        current = validate_target(current)
        if request.client_key is not None:
            pending = dict(current.get("pending_links", {}))
            if request.client_key not in pending and len(pending) >= MAX_REQUIREMENTS:
                raise ResourceStateError("requirements_limit_exceeded")
            pending[request.client_key] = list(dict.fromkeys([*pending.get(request.client_key, []), *linked]))
            return {**current, "pending_links": pending}
        requirements = {**current["requirements"]}
        row = {**requirements[request.requirement_id]}
        if request.user_confirmed:
            selected = {item["candidate_ref"]: item for item in installed if item["candidate_ref"] in linked}
            confirm_installed_resources(row, selected)
        else:
            row["linked_refs"] = list(dict.fromkeys([*row.get("linked_refs", []), *linked]))
            row["needs_link_verification"] = True
        requirements[request.requirement_id] = row
        return {**current, "requirements": requirements}

    await flow.update_resource_state(scope, store)


def confirm_installed_resources(row: dict, selected: dict[str, dict]) -> None:
    """Record a user's coverage choice using the authorized installed catalog."""
    existing = {item["candidate_ref"]: item for item in row.get("installed", [])}
    existing.update({ref: flow._candidate(resource, None) for ref, resource in selected.items()})
    row["installed"] = list(existing.values())
    row["accepted"] = list(dict.fromkeys([*row.get("accepted", []), *selected]))
    row.pop("needs_link_verification", None)
    row["resource_revisions"] = {
        **row.get("resource_revisions", {}),
        **{ref: flow.semantic.resource_revision(resource) for ref, resource in selected.items()},
    }
