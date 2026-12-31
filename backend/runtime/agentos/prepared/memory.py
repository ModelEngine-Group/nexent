# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind prepared Memory tools to an admitted Runtime conversation."""

import asyncio
import logging

from agentos.protocol import (
    MEMORY_SEARCH_EMPTY,
    MEMORY_SEARCH_VECTOR_UNAVAILABLE,
    PREPARED_MEMORY_RESULT_LIMIT,
    AgentMemoryStore,
    AgentMemoryStored,
    memory_context_requires_search,
)
from nexent.core.agents.orchestration.builtin_tools import STORE_MEMORY_TOOL, build_store_memory_tool
from agentos.identity import ServicePrincipal
from plugins.memory.io import memory_write_deadline, optional_memory_io, remaining_time
from infrastructure.rdb.memory_prompt import read_prompt_memory_hits
from nexent.core.agents.prompt import AgentPromptComposer
from nexent.core.tools.search_memory_tool import SearchMemoryTool
from nexent.memory.models import MemoryLayer, MemorySearchContext, MemorySearchRequest, MemorySearchResult
from nexent.memory.service import MemoryService
from runtime.agentos.memory.router import get_memory_store_service
from runtime.agentos.memory.delivery import notify_memory_stored
from tools.local.system_descriptions import read_system_tool_descriptions, system_tool_description

logger = logging.getLogger(__name__)


def materialize_memory(resource, actor: ServicePrincipal, conversation_id: int | None):
    bindings = [tool for tool in resource.tools if tool.tool_id == STORE_MEMORY_TOOL]
    items = resource.evaluation_options.context_items if resource.evaluation_options else None
    context_types = {item.get("type") for item in items or []}
    search = resource.memory_search
    if (search is not None or bindings or context_types & {"memory", "long_term_memory"}) and not conversation_id:
        raise ValueError("Prepared Memory requires a persistent conversation")
    if search is None and any(memory_context_requires_search(item) for item in items or []):
        raise ValueError("Prepared Memory context requires a search binding")
    events = search.observer_events() if search is not None else []
    if not bindings:
        return {}, events
    if len(bindings) != 1 or bindings[0].version != "1" or bindings[0].parameters or bindings[0].credential_ref:
        raise ValueError("Unsupported prepared Memory store binding")

    async def store(payload):
        deadline = memory_write_deadline()
        async with asyncio.timeout(remaining_time(deadline)):
            return await bounded_store(payload, deadline)

    async def bounded_store(payload, deadline):
        receipt = await get_memory_store_service().store(AgentMemoryStore(
            agent_id=resource.agent_id, agent_version_no=resource.version_no,
            conversation_id=conversation_id, content=payload["content"],
            idempotency_key=payload["idempotency_key"],
        ), actor, deadline=deadline)
        try:
            async with asyncio.timeout(max(0.001, remaining_time(deadline) - 0.01)):
                await notify_memory_stored(AgentMemoryStored(
                    memory_id=receipt.memory_id, agent_id=resource.agent_id,
                    agent_version_no=resource.version_no, conversation_id=conversation_id,
                ), actor)
        except TimeoutError:
            logger.warning("External Memory notification exceeded write budget memory_id=%s", receipt.memory_id)
        return receipt.model_dump()

    description_en, description_zh = system_tool_description(
        read_system_tool_descriptions(actor.tenant_id), STORE_MEMORY_TOOL,
    )
    tool = build_store_memory_tool({
        "tenant_id": actor.tenant_id, "user_id": actor.user_id, "agent_id": str(resource.agent_id),
        "conversation_id": str(conversation_id), "memory_service": MemoryService(backend_store=store),
    }, description=description_en, description_zh=description_zh)
    return {STORE_MEMORY_TOOL: tool}, events


def recheck_prepared_memory(
    resource, config, actor: ServicePrincipal, conversation_id: int, language: str, *, deadline: float,
) -> None:
    """Refresh selected short-term context and observer events before prompt assembly."""
    search = resource.memory_search
    if search is not None and (search.local_hits or search.local_hits is None):
        result = MEMORY_SEARCH_EMPTY
        if search.result == MEMORY_SEARCH_VECTOR_UNAVAILABLE:
            result = search.result
        if search.local_hits:
            request = MemorySearchRequest(
                query=search.query, tenant_id=actor.tenant_id, user_id=actor.user_id,
                agent_id=str(resource.agent_id), conversation_id=str(conversation_id), layers=[MemoryLayer.AGENT],
            )
            records = asyncio.run(optional_memory_io(
                "prompt-memory-final-recheck", read_prompt_memory_hits, request,
                [hit.record_id for hit in search.local_hits], deadline=deadline,
            )) or {}
            context = MemorySearchContext(
                agent_short_term=[
                    MemorySearchResult(
                        memory_id=hit.record_id, content=records[hit.record_id]["content"], score=hit.score,
                        layer=MemoryLayer.AGENT,
                    )
                    for hit in search.local_hits if hit.record_id in records
                ],
                external=[
                    MemorySearchResult(
                        content=hit.content, score=hit.score, layer=MemoryLayer.AGENT, source=hit.source, is_external=True,
                    )
                    for hit in search.external_hits
                ],
            )
            result = SearchMemoryTool().format_search_context(context)[:PREPARED_MEMORY_RESULT_LIMIT]
        # Result-only snapshots cannot establish whether their legacy hits are still eligible.
        config.pre_run_tool_events = search.model_copy(update={"result": result}).observer_events()
        config.context_items = [
            item for item in config.context_items or []
            if not memory_context_requires_search({"type": item.type, "content": item.content})
        ]
        if result.startswith("Found "):
            (item,) = AgentPromptComposer.memory_context_items(
                [{"memory": result, "memory_level": "agent"}], search.query, language,
            )
            config.context_items.append(item.model_copy(update={"id": "memory:agent_short_term"}))
    for child, child_config in zip(resource.subagents, config.worker_agents, strict=True):
        recheck_prepared_memory(child, child_config, actor, conversation_id, language, deadline=deadline)
