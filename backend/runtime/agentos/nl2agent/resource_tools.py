# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run Creator discovery, verification and resource card tools inside Runtime."""

import json
import logging
from uuid import uuid4

from nexent.core.concurrency import run_blocking
from pydantic import TypeAdapter, ValidationError

from contracts.errors.exceptions import AgentDraftEditError, UnauthorizedError
from contracts.nl2agent.resources import (
    MAX_REQUIREMENTS,
    MAX_REQUIREMENTS_PER_VERIFICATION_BATCH,
    BilingualSearchQueries,
    Identifier,
    RequirementDiscoveryInput,
    VerificationCheck,
)
from runtime.model import resource_embeddings
from tools.nl2agent.resources import flow
from tools.nl2agent.binding_facts import verified_binding_facts
from tools.nl2agent.binding_facts import verified_binding_refs
from tools.nl2agent.resources.recommendation import Nl2AgentResourceError, recommend_installed_resources
from tools.nl2agent.tool_config import NL2AGENT_RECEIPT_KEY
from infrastructure.rdb.nl2agent_binding_records import read_creator_binding_records, read_creator_catalog_records
from infrastructure.rdb.nl2agent_drafts import authorize_creator_draft
from infrastructure.rdb.nl2agent_installable_records import (
    read_creator_repository_mcp_states, read_visible_creator_repository_mcps,
)
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
from runtime.agentos.nl2agent.catalog import load_installable_catalog, project_creator_catalog

logger = logging.getLogger(__name__)
_requirements = TypeAdapter(list[RequirementDiscoveryInput])
_checks = TypeAdapter(list[VerificationCheck])
_search_queries = TypeAdapter(dict[Identifier, BilingualSearchQueries])


async def _read(scope, name, function, *args, **kwargs):
    return await run_blocking(
        "nl2agent-" + name, function, scope.agent_id, scope.tenant_id, scope.user_id, *args,
        lane="control-io", owner="runtime", **kwargs,
    )


async def _installed(scope):
    records = await _read(scope, "installed-catalog", read_creator_catalog_records)
    return await run_blocking(
        "nl2agent-project-installed-catalog", project_creator_catalog, records, scope.tenant_id,
        lane="control-io", owner="runtime",
    )


async def _installable(scope):
    return await _read(scope, "installable-catalog", load_installable_catalog)


async def _mcp_status(scope, candidates):
    ids = {int(item["candidate_ref"].split(":", 1)[1])
           for item in candidates if item["source"] == "TENANT_MCP_REPOSITORY"}
    return await _read(scope, "repository-mcps", read_creator_repository_mcp_states, ids) if ids else {}


async def _recommend_installed(scope, candidates, recommended, catalog, binding_facts):
    records = await _read(scope, "resource-bindings", read_creator_binding_records)

    async def draft_description():
        return str(records["draft"].get("description") or "")

    return await recommend_installed_resources(
        catalog=catalog, candidates=candidates, recommended_refs=recommended,
        bound_instances=records["tools"],
        bound_skill_params={f"skill:{row['skill_id']}": row.get("config_values") for row in records["skills"]},
        shared_bound_skill_refs={f"skill:{row['skill_id']}" for row in records["skills"]
                                 if row.get("uses_shared_tool_config")},
        selected_skill_tools={f"skill:{row['skill_id']}": row["selected_tool_ids"] for row in records["skills"]
                              if row.get("selected_tool_ids")},
        load_knowledge=None, draft_description=draft_description, binding_facts=binding_facts,
    )


def _sources():
    return flow.ResourceSources(
        lambda scope, record: resource_embeddings.create_embedding_model(record),
        _installed, _installable, _mcp_status, _recommend_installed, _bound_refs,
    )


async def _visible_repository_mcps(scope, refs):
    if not refs:
        return {}
    ids = {int(ref.split(":", 1)[1]) for ref in refs}
    records = await _read(scope, "visible-repository-mcps", read_visible_creator_repository_mcps, ids)
    visible = {}
    for row in records:
        visible.setdefault(f"tenant_mcp_repository:{row['market_id']}", []).append(row)
    return visible


async def _bound_refs(scope):
    records = await _read(scope, "resource-bindings", read_creator_binding_records)
    catalog = await run_blocking(
        "nl2agent-project-bound-catalog", project_creator_catalog, records, scope.tenant_id,
        lane="control-io", owner="runtime",
    )
    facts = verified_binding_facts(catalog, records["tools"], records["skills"])
    return verified_binding_refs(facts)


async def apply_resource_card(scope, subtype, action, data, *, resume_confirmation=False, validate_only=False):
    sources = _sources()

    async def check_batch(scope, state):
        return await flow._authorized_batch_result(scope, state, sources=sources)

    async def recheck(scope, state, edits):
        return await flow.repository_tools_to_recheck(
            scope, state, edits, visible_mcps=_visible_repository_mcps, installed=sources.installed,
        )

    async def continued(scope, state, action):
        async def show(scope):
            return await flow.show_card(scope, sources=sources)

        return await flow.continue_confirmed_requirements(scope, state, action, card_for_scope=show)

    return await flow.apply_card_action(
        scope, subtype, action, data, authorized_batch=check_batch, repository_rechecks=recheck,
        bound_refs=_bound_refs, continue_requirements=continued,
        resume_confirmation=resume_confirmation, validate_only=validate_only,
    )


def _error(code, retryable=False):
    return {"status": "error", "code": code, "retryable": retryable}


async def _run(scope: ResourceScope, operation, *args):
    try:
        if not scope.run_id or not scope.conversation_id:
            raise ResourceStateError("invalid_resource_context")
        await _read(scope, "authorize-resource-tool", authorize_creator_draft)
        return True, await operation(scope, *args, sources=_sources())
    except flow.VerificationBatchRetry as exc:
        return False, {**exc.result, **_error(exc.code, exc.retryable), "next_step": "verify_resources"}
    except (ResourceStateError, Nl2AgentResourceError) as exc:
        return False, _error(exc.code, exc.retryable)
    except AgentDraftEditError as exc:
        return False, _error(exc.code)
    except (PermissionError, UnauthorizedError):
        return False, _error("unauthorized")
    except Exception:
        logger.exception("Runtime NL2Agent resource tool failed")
        return False, _error("resource_workflow_failed", retryable=True)


async def discover_requirements(scope, requirements=None, purpose="generate", search_queries=None) -> dict:
    if requirements is not None and len(requirements) > MAX_REQUIREMENTS:
        return {**_error("requirements_limit_exceeded"), "max_requirements": MAX_REQUIREMENTS}
    try:
        parsed = None if requirements is None else _requirements.validate_python(requirements)
        if search_queries is not None and (requirements is not None or not 1 <= len(search_queries) <= MAX_REQUIREMENTS):
            return _error("invalid_search_queries")
        queries = None if search_queries is None else _search_queries.validate_python(search_queries)
    except ValidationError:
        return _error("invalid_requirements")
    _, result = await _run(scope, flow.discover, parsed, purpose, queries)
    return result


def _tool_result(content, meta=None):
    return {"agentos_tool_result": True, "content": [{"type": "text", "text": json.dumps(content, ensure_ascii=False)}],
            "meta": meta}


async def verify_requirements(scope, verification_batch_id, checks) -> dict:
    if not verification_batch_id or not 1 <= len(checks) <= MAX_REQUIREMENTS_PER_VERIFICATION_BATCH:
        return _tool_result(_error("invalid_verification"))
    try:
        parsed = _checks.validate_python(checks)
    except ValidationError:
        return _tool_result(_error("invalid_verification"))
    authorized, result = await _run(scope, flow.verify, verification_batch_id, parsed)
    if not authorized or result.get("verification_batch_id") is not None or result.get("next_step"):
        return _tool_result(result)
    return await show_resource_card(scope)


async def show_resource_card(scope) -> dict:
    authorized, result = await _run(scope, flow.show_card)
    if not authorized:
        return _tool_result(result)
    if result is None:
        return _tool_result({"status": "success", "card_required": False})
    return _tool_result({"status": "success", "card_required": True}, {NL2AGENT_RECEIPT_KEY: {
        "event_id": uuid4().hex, "run_id": scope.run_id, "conversation_id": scope.conversation_id, "payload": result,
    }})
