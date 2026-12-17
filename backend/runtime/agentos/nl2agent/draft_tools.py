# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run resource tools locally and route Agent draft commands to their owner."""

import asyncio
import json
import logging

from agentos.protocol import NL2AgentToolCall
from infrastructure.agentos_client import management_client
from agentos.creator_ingress import CreatorDraftCommand, DRAFT_ARGUMENTS
from contracts.errors.exceptions import (
    AgentDraftEditError,
    UnauthorizedError,
)
from contracts.nl2agent_resource_tools import (
    INSTALLED_RESOURCE_SOURCES,
    UNINSTALLED_RESOURCE_SOURCES,
    RecommendResourcesInput,
    RecommendResourcesOutput,
    SearchInstalledResourcesInput,
    SearchUninstalledResourcesInput,
    _dump_resource_search_input_error,
    _dump_resource_tool_error,
    build_nl2a_wrapper,
)
from nexent.core.concurrency import ManagedTaskSpec, run_blocking
from pydantic import ValidationError
from runtime.agentos.nl2agent.catalog import (
    load_installable_catalog,
    project_creator_catalog,
)
from runtime.agentos.nl2agent.knowledge_catalog import load_visible_knowledge
from runtime.agentos.nl2agent import resource_tools as nl2agent_resource_tools
from runtime.agentos.nl2agent.prompt import (
    read_generation_context,
)
from runtime.execution.threads import runtime_thread_manager

from infrastructure.agentos_identity import ServicePrincipal
from agent_execution.nl2agent.receipt import extract_nl2agent_receipt
from agent_execution.nl2agent.resource_ranking import _rank_resource_catalog
from agent_execution.nl2agent.resource_recommendation import (
    Nl2AgentResourceError,
    recommend_installable_resources,
    recommend_installed_resources,
)
from infrastructure.nl2agent_tool_scope import (
    NL2AgentToolScope,
    load_nl2agent_tool_grant,
)
from infrastructure.rdb.nl2agent_binding_records import (
    read_creator_binding_records,
    read_creator_catalog_records,
)
from infrastructure.rdb.nl2agent_drafts import authorize_creator_draft
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError

logger = logging.getLogger(__name__)
_TIMEOUT_SECONDS = 180


_ARGUMENTS = {
    **{tool: (fields, set()) for tool, fields in DRAFT_ARGUMENTS.items()},
    "discover_requirements": (set(), {"requirements", "purpose", "search_queries"}),
    "verify_requirements": ({"verification_batch_id", "checks"}, set()),
    "show_resource_card": (set(), set()),
    "wrapper": ({"subtype"}, {"questions", "resource_result"}),
    "search_installed_resources": ({"requirements"}, set()),
    "search_uninstalled_resources": ({"requirements"}, {"exclude_refs"}),
    "recommend_resources": ({"candidates", "recommended_refs"}, set()),
    "read_generation_context": (set(), {"goal"}),
}


def handles_draft_tool(call: NL2AgentToolCall) -> bool:
    return call.tool in _ARGUMENTS


def _resource_scope(scope: NL2AgentToolScope) -> ResourceScope:
    return ResourceScope(scope.tenant_id, scope.user_id, scope.agent_id, scope.conversation_id, scope.run_id)


def _error(code, *, retryable=False, **details) -> str:
    return json.dumps({"status": "error", "code": code, "retryable": retryable, **details}, separators=(",", ":"))


async def _draft_io(name, function, *args):
    return await run_blocking(name, function, *args, lane="control-io", owner="runtime")


async def _generation_context(scope: NL2AgentToolScope, goal) -> dict:
    def error(code, *, retryable=False):
        return {"status": "error", "code": code, "retryable": retryable}

    if goal not in ("prompt", "complete", "partial"):
        return error("invalid_generation_goal")
    if not scope.run_id or not scope.conversation_id:
        return error("invalid_resource_context")
    try:
        return await read_generation_context(_resource_scope(scope), goal)
    except ResourceStateError as exc:
        return error(exc.code, retryable=exc.retryable)
    except AgentDraftEditError as exc:
        return error(exc.code)
    except Exception:
        logger.exception("Runtime could not read NL2Agent generation context")
        return error("resource_workflow_failed", retryable=True)


def _tool_result(content, meta):
    return {"agentos_tool_result": True, "content": [{"type": "text", "text": content}], "meta": meta}


def _rank_installed_resources(scope: NL2AgentToolScope, payload: SearchInstalledResourcesInput) -> dict:
    records = read_creator_catalog_records(scope.agent_id, scope.tenant_id, scope.user_id)
    catalog = project_creator_catalog(records, scope.tenant_id)
    return _rank_resource_catalog(requirements=payload.requirements, catalog=catalog).model_dump(mode="json")


async def _search_installed_resources(scope: NL2AgentToolScope, requirements) -> dict:
    try:
        payload = SearchInstalledResourcesInput(requirements=requirements)
    except ValidationError as exc:
        return _dump_resource_search_input_error(exc)
    try:
        return await _draft_io("nl2agent-search-installed", _rank_installed_resources, scope, payload)
    except AgentDraftEditError as exc:
        return _dump_resource_tool_error(exc.code, retryable=False)
    except (PermissionError, UnauthorizedError):
        return _dump_resource_tool_error("unauthorized", retryable=False)
    except Exception:
        logger.exception("Runtime could not search installed NL2Agent resources")
        return _dump_resource_tool_error("resource_search_failed", retryable=True)


async def _read_installable_catalog(scope: NL2AgentToolScope) -> list[dict]:
    return await _draft_io("nl2agent-installable-catalog", load_installable_catalog,
                           scope.agent_id, scope.tenant_id, scope.user_id)


async def _search_uninstalled_resources(scope: NL2AgentToolScope, requirements, exclude_refs=None) -> dict:
    try:
        payload = SearchUninstalledResourcesInput(requirements=requirements, exclude_refs=exclude_refs or [])
    except ValidationError as exc:
        return _dump_resource_search_input_error(exc)
    try:
        catalog = await _read_installable_catalog(scope)
        excluded = set(payload.exclude_refs)
        return _rank_resource_catalog(
            requirements=payload.requirements,
            catalog=[item for item in catalog if item["candidate_ref"] not in excluded],
        ).model_dump(mode="json")
    except AgentDraftEditError as exc:
        return _dump_resource_tool_error(exc.code, retryable=False)
    except (PermissionError, UnauthorizedError):
        return _dump_resource_tool_error("unauthorized", retryable=False)
    except Exception:
        logger.exception("Runtime could not search installable NL2Agent resources")
        return _dump_resource_tool_error("resource_search_failed", retryable=True)


def _read_creator_recommendations(scope: NL2AgentToolScope):
    records = read_creator_binding_records(scope.agent_id, scope.tenant_id, scope.user_id, include_unbound=True)
    return records, project_creator_catalog(records, scope.tenant_id)


async def _recommend_installed(scope: NL2AgentToolScope, candidates, recommended_refs) -> RecommendResourcesOutput:
    records, catalog = await _draft_io("nl2agent-installed-recommendations", _read_creator_recommendations, scope)

    async def load_knowledge(tool_name):
        return await _draft_io("nl2agent-visible-knowledge", load_visible_knowledge,
                               tool_name, scope.user_id, scope.tenant_id)

    async def draft_description():
        return str(records["draft"].get("description") or "")

    return await recommend_installed_resources(
        catalog=catalog, candidates=candidates, recommended_refs=recommended_refs,
        bound_instances=records["tools"], bound_skill_params={},
        load_knowledge=load_knowledge, draft_description=draft_description,
    )


async def _recommend_resources(scope: NL2AgentToolScope, candidates, recommended_refs) -> dict:
    try:
        payload = RecommendResourcesInput(candidates=candidates, recommended_refs=recommended_refs)
    except ValidationError:
        return _dump_resource_tool_error("invalid_candidates", retryable=False)
    try:
        sources = {candidate.source for candidate in payload.candidates}
        if sources <= INSTALLED_RESOURCE_SOURCES:
            result = await _recommend_installed(scope, payload.candidates, payload.recommended_refs)
        elif sources <= UNINSTALLED_RESOURCE_SOURCES:
            catalog = await _read_installable_catalog(scope)
            result = recommend_installable_resources(catalog, payload.candidates, payload.recommended_refs)
        else:
            raise Nl2AgentResourceError("invalid_candidates")
        return result.model_dump(mode="json")
    except AgentDraftEditError as exc:
        return _dump_resource_tool_error(exc.code, retryable=False)
    except Nl2AgentResourceError as exc:
        return _dump_resource_tool_error(exc.code, retryable=exc.retryable)
    except (PermissionError, UnauthorizedError):
        return _dump_resource_tool_error("unauthorized", retryable=False)
    except Exception:
        logger.exception("Runtime could not resolve NL2Agent resource recommendations")
        return _dump_resource_tool_error("resource_resolution_failed", retryable=True)


async def _wrapper_card(scope: NL2AgentToolScope, arguments: dict) -> dict | str:
    subtype = arguments["subtype"]
    resource_result = arguments.get("resource_result")
    try:
        await _draft_io("nl2agent-card-draft", authorize_creator_draft, scope.agent_id, scope.tenant_id, scope.user_id)
        if subtype != "requirement_clarification":
            supplied = RecommendResourcesOutput.model_validate(resource_result)
            candidates = [item.candidate for item in supplied.resources]
            installing = subtype == "suggested_resource_installation"
            allowed = UNINSTALLED_RESOURCE_SOURCES if installing else INSTALLED_RESOURCE_SOURCES
            if (installing and not candidates) or any(candidate.source not in allowed for candidate in candidates):
                raise ValueError(f"invalid resources for {subtype}")
            selected = [item.candidate.candidate_ref for item in supplied.resources if item.recommendation == "recommended"]
            if installing:
                catalog = await _read_installable_catalog(scope)
                resource_result = recommend_installable_resources(catalog, candidates, selected)
            elif candidates:
                resource_result = await _recommend_installed(scope, candidates, selected)
    except AgentDraftEditError as exc:
        return _error(exc.code)
    except (PermissionError, UnauthorizedError):
        return _error("unauthorized")

    try:
        output = build_nl2a_wrapper(subtype, scope.agent_id, resource_result, arguments.get("questions"))
    except ValueError:
        if subtype != "requirement_clarification":
            raise
        return _error("invalid_clarification_questions")
    converted = extract_nl2agent_receipt(output, scope.run_id, scope.conversation_id, card=True)
    if converted is None:
        return output
    content, meta = converted
    return _tool_result(content, meta)


async def execute_draft_tool(call: NL2AgentToolCall, actor: ServicePrincipal) -> dict | str | None:
    if not handles_draft_tool(call):
        raise ValueError("Unsupported local NL2Agent draft operation")
    required, optional = _ARGUMENTS[call.tool]
    if not required <= call.arguments.keys() <= required | optional:
        raise ValueError("Invalid NL2Agent tool arguments")
    if call.tool in DRAFT_ARGUMENTS:
        command = CreatorDraftCommand.model_validate(call.model_dump())
        return await management_client().creator_draft_command(command, actor.user_id, actor.tenant_id)
    scope = await _draft_io("nl2agent-tool-grant", load_nl2agent_tool_grant, call, actor)
    if scope is None:
        return None
    if call.tool in {"discover_requirements", "verify_requirements", "show_resource_card"}:
        handler = getattr(nl2agent_resource_tools, call.tool)
        return await handler(_resource_scope(scope), **call.arguments)
    if call.tool == "wrapper":
        return await _wrapper_card(scope, call.arguments)
    if call.tool == "search_installed_resources":
        return await _search_installed_resources(scope, call.arguments["requirements"])
    if call.tool == "search_uninstalled_resources":
        return await _search_uninstalled_resources(scope, **call.arguments)
    if call.tool == "recommend_resources":
        return await _recommend_resources(scope, **call.arguments)
    if call.tool == "read_generation_context":
        return await _generation_context(scope, call.arguments.get("goal", "prompt"))
    raise ValueError("Unsupported draft operation")


def invoke_draft_tool(call: NL2AgentToolCall, actor: ServicePrincipal) -> dict | str:
    def run():
        return asyncio.run(asyncio.wait_for(execute_draft_tool(call, actor), timeout=_TIMEOUT_SECONDS))

    try:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            result = run()
        else:
            result = runtime_thread_manager.run_sync(
                "creator-tool", ManagedTaskSpec(task_name="nl2agent-draft-tool", owner="runtime"),
                run, timeout=_TIMEOUT_SECONDS + 1,
            )
    except Exception as exc:
        raise RuntimeError("NL2Agent draft tool service is unavailable") from exc
    if result is None:
        raise RuntimeError("NL2Agent draft tool run is unavailable")
    return result
