# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Search, verify and confirm the resources used by a single NL2Agent draft."""

import hashlib
from uuid import uuid4

from nexent.core.concurrency import run_blocking

from contracts.nl2agent_resources import (
    MAX_REQUIREMENTS,
    RequirementEdit,
    ResourceCardAction,
    ResourceInstallationRequest,
    ResourceInstallationAttemptRequest,
    ResourceLinkRequest,
)
from management.services.agent import nl2agent as legacy
from infrastructure import nl2agent_resource_flow as flow
from services.nl2agent_state_service import (
    ResourceScope,
    ResourceState,
    ResourceStateError,
    require_current_card,
)
from contracts.nl2agent_resource_tools import ResourceCandidate

from infrastructure.nl2agent_resource_flow import (
    VerificationBatchRetry as VerificationBatchRetry,
    coverage_rows as coverage_rows,
)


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
    return flow.ResourceSources(_installed, _installable, _repository_mcp_installation_status, _recommend_installed)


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
        lane="control-io", owner="services.nl2agent_resource_flow",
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


async def _repository_tools_to_recheck(
    scope: ResourceScope, state: ResourceState, edits: list[RequirementEdit],
) -> dict[str, list[str]]:
    """Resume coverage for unchanged rows when actual tools from a verified MCP appear."""
    retained = {edit.requirement_id: edit.query for edit in edits}
    refs_by_requirement = {
        row["requirement_id"]: [
            item["candidate_ref"] for item in row["installable_resources"]
            if item["source"] == "TENANT_MCP_REPOSITORY"
        ]
        for row in flow.coverage_rows(state)
        if retained.get(row["requirement_id"]) == row["query"]
    }
    records = await _visible_repository_mcps(scope, {ref for refs in refs_by_requirement.values() for ref in refs})
    enabled_names = {
        ref: {record["mcp_name"] for record in group if record.get("enabled") and record.get("mcp_name")}
        for ref, group in records.items()
    }
    if not any(enabled_names.values()):
        return {}
    catalog = await legacy._load_installed_resource_catalog(tenant_id=scope.tenant_id, user_id=scope.user_id)
    rechecks = {}
    for key, refs in refs_by_requirement.items():
        names = {name for ref in refs for name in enabled_names.get(ref, ())}
        row = state["requirements"][key]
        tools = [
            item for item in catalog
            if item["source"] == "MCP_TOOL" and item.get("mcp_service_name") in names
        ]
        candidates = flow._rank(key, row["query"], tools, search_query=row.get("search_query"), minimum_score=0,
                           search_queries=row.get("search_queries"))
        preferred = [item["candidate_ref"] for item in candidates]
        previous = {item["candidate_ref"] for item in row.get("installed", [])}
        if any(ref not in previous for ref in preferred):
            rechecks[key] = preferred
    return rechecks


async def apply_card_action(
    scope: ResourceScope, subtype: str, action: str, data: ResourceCardAction, *, resume_confirmation: bool = False,
    validate_only: bool = False,
) -> dict:
    if subtype != "requirement_resources":
        raise ResourceStateError("resource_card_stale")
    if action == "return_requirements":
        raise ResourceStateError("invalid_resource_action")
    if action in {"continue", "retry_generation"}:
        current_state = await flow.read_resource_state(scope)
        if current_state and current_state.get("purpose") == "recommend":
            raise ResourceStateError("invalid_resource_action")
    if subtype == "requirement_resources" and action == "retry_generation":
        def retry(current):
            if not current or current["conversation_id"] != scope.conversation_id or current["card"] is not None:
                raise ResourceStateError("resource_card_stale")
            if current.get("continuation") != {"id": data.card_id, "version": data.state_version}:
                raise ResourceStateError("resource_card_stale")
            return {**current, "run_id": scope.run_id}

        if validate_only:
            retry(await flow.read_resource_state(scope))
            return {"validated": True}
        updated = await flow.update_resource_state(scope, retry)
        return {"purpose": updated["purpose"], "action": "continue", "retry_prompt": True,
                "confirmed_requirements": updated.get("confirmed_requirements", [])}
    state = await flow.read_resource_state(scope)
    if (
        resume_confirmation and action == "confirm_requirements"
        and subtype == "requirement_resources"
        and state and state["card"] is None
    ):
        def resume(current):
            # The creator has already matched the exact retry to the most recent failed turn.
            if (not current or current["conversation_id"] != scope.conversation_id
                    or current["version"] != data.state_version + 1 or current["card"] is not None):
                raise ResourceStateError("resource_card_stale")
            return {**current, "run_id": scope.run_id}

        if validate_only:
            resume(state)
            return {"validated": True}
        updated = await flow.update_resource_state(scope, resume)
        return await _continue_confirmed_requirements(scope, updated, action)

    state = require_current_card(state, scope, subtype, data)
    repository_rechecks = (
        await _repository_tools_to_recheck(scope, state, data.requirements)
        if action == "confirm_requirements" and data.requirements else {}
    )
    if subtype == "requirement_resources" and action == "continue":
        await _authorized_batch_result(scope, state)
        if any("accepted" not in row or row.get("needs_link_verification") for row in state["requirements"].values()):
            raise ResourceStateError("verification_incomplete")
        if data.selected_resource_refs is None:
            raise ResourceStateError("invalid_resource_action")
        rows = flow.coverage_rows(state)
        allowed = {item["candidate_ref"] for row in rows for item in row["covered_resources"]}
        _, bound = await legacy._load_verified_nl2agent_state(
            agent_id=scope.agent_id, tenant_id=scope.tenant_id, user_id=scope.user_id,
        )
        actual = {f'{item["resource_type"]}:{item["resource_id"]}' for item in bound}
        confirmed_requirements = [
            {"query": row["query"], "required": row["required"],
             "bound": any(item["candidate_ref"] in actual for item in row["covered_resources"])}
            for row in rows
        ]
        selected = set(data.selected_resource_refs)
        if not selected <= allowed or not selected <= actual:
            raise ResourceStateError("binding_not_ready")
        if any(not row["bound"] for row in confirmed_requirements):
            raise ResourceStateError("required_resource_not_bound")

    def accept(current):
        current = require_current_card(current, scope, subtype, data)
        current = {**current, "run_id": scope.run_id}
        if subtype == "requirement_resources" and action == "confirm_requirements":
            if data.requirements is None:
                raise ResourceStateError("invalid_resource_action")
            current = flow.apply_requirement_edits(current, data.requirements)
            for key, refs in repository_rechecks.items():
                row = current["requirements"][key]
                row["repository_tool_refs"] = refs
                for field in ("accepted", "installed", "installable"):
                    row.pop(field, None)
        elif subtype == "requirement_resources" and action == "use_recommendation":
            if current["purpose"] != "recommend":
                raise ResourceStateError("invalid_resource_action")
            current = {**current, "purpose": "bind"}
        elif subtype == "requirement_resources" and action == "continue":
            current = {**current, "continuation": {"id": data.card_id, "version": data.state_version},
                       "confirmed_requirements": confirmed_requirements}
        elif action != "continue":
            raise ResourceStateError("invalid_resource_action")
        return {**current, "previous_card_id": data.card_id, "card": None, "submitted_batches": {}, "version": current["version"] + 1}

    if validate_only:
        accept(state)
        return {"validated": True}
    updated = await flow.update_resource_state(scope, accept)
    if action in {"confirm_requirements", "use_recommendation"}:
        return await _continue_confirmed_requirements(scope, updated, action)
    return {"purpose": updated["purpose"], "action": action,
            **({"confirmed_requirements": updated["confirmed_requirements"]} if action == "continue" else {})}


async def _continue_confirmed_requirements(scope: ResourceScope, state: ResourceState, action: str) -> dict:
    if any("accepted" not in row for row in state["requirements"].values()):
        return {"purpose": state["purpose"], "action": action, "next_step": "verify_resources"}
    card = await show_card(scope)
    if card is not None:
        return {"card": card}
    if state["purpose"] == "generate":
        return {"purpose": "generate", "action": action, "confirmed_requirements": [],
                "next_step": "generate_prompt"}
    return {"purpose": state["purpose"], "action": action}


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
        lane="control-io", owner="services.nl2agent_resource_flow",
    )
    if result:
        if previous is None and candidate["source"] != "NEXENT_OFFICIAL_SKILL" and request.target_name:
            raise ResourceStateError("installation_name_conflict")
        return {"status": "installed", **result}
    if previous and request.operation != "release":
        return {"status": "pending", "target_name": target_name}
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
            lane="control-io", owner="services.nl2agent_resource_flow",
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
            lane="control-io", owner="services.nl2agent_resource_flow",
        )
        service_name = mcp.get("mcp_name") if mcp and mcp.get("created_by") == scope.user_id else None
        linked = [
            item["candidate_ref"] for item in installed
            if service_name and item["source"] == "MCP_TOOL" and item.get("mcp_service_name") == service_name
        ]
        config = mcp.get("config_json") if service_name else None
        if isinstance(config, dict) and "openapi" in config:
            from management.db.tool.outer_api import query_available_openapi_services

            services = await run_blocking(
                "nl2agent-openapi-services", query_available_openapi_services, scope.tenant_id,
                lane="control-io", owner="services.nl2agent_resource_flow",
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
        row["linked_refs"] = list(dict.fromkeys([*row.get("linked_refs", []), *linked]))
        row["needs_link_verification"] = True
        requirements[request.requirement_id] = row
        return {**current, "requirements": requirements}

    await flow.update_resource_state(scope, store)
