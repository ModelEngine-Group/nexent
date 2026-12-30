# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Retrieve scoped, bounded Memory context for a Runtime-owned turn."""

import asyncio
import logging
from time import monotonic
from dataclasses import dataclass
from functools import lru_cache

from agentos.protocol import (
    MEMORY_SEARCH_EMPTY,
    MEMORY_SEARCH_VECTOR_UNAVAILABLE,
    PREPARED_MEMORY_RESULT_LIMIT,
    AgentResource,
    EvaluationAgentOptions,
    PreparedAgentRun,
    PreparedExternalMemoryHit,
    PreparedMemoryHit,
    PreparedMemorySearch,
    ToolBinding,
)
from contracts.constants import environment
from infrastructure.system_configuration.runtime import get_config_snapshot
from nexent.core.agents.prompt import AgentPromptComposer
from nexent.core.concurrency import (
    ManagedTaskSpec,
    get_current_thread_manager,
    get_default_thread_manager,
)
from nexent.core.tools.search_memory_tool import SearchMemoryTool
from nexent.memory.models import (
    ExternalMemoryItem,
    MemoryLayer,
    MemorySearchRequest,
    MemorySearchResult,
    PipelineConfig,
)
from nexent.memory.policy import MemoryRetrievalPolicy
from nexent.memory.retrieval.pipeline import RetrievalPipeline
from nexent.monitor.phase_capture import trace_phase
from runtime.agentos.memory.router import _load_embedding, get_memory_store_service
from runtime.agentos.memory.delivery import external_memory_provider

from nexent.core.agents.prompt.selection import (
    filter_agent_prompt_tools,
    should_enable_memory_tool_policy,
)
from nexent.core.agents.orchestration.builtin_tools import STORE_MEMORY_TOOL, build_store_memory_tool
from tools.local.system_descriptions import read_system_tool_descriptions, system_tool_description
from agentos.identity import ServicePrincipal
from plugins.memory.telemetry import (
    TRACE_DETAIL_LIMIT, TRACE_PAYLOAD_ITEMS, memory_facts, memory_payload, memory_payload_enabled, memory_sample,
    memory_span, memory_text,
)
from plugins.memory.io import memory_deadline, optional_memory_io, remaining_time
from infrastructure.rdb.memory_prompt import (
    read_active_agent_memory_ids,
    read_prompt_memory_hits,
    read_prompt_memory_settings,
    record_prompt_memory_hits,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PromptMemory:
    long_term_items: list[dict]
    search: PreparedMemorySearch | None


_MANAGED_PIPELINE_KEYS = (
    "MMR_LAMBDA",
    "MMR_CANDIDATE_TOP_K",
    "MMR_FINAL_TOP_K",
    "MMR_DUPLICATE_THRESHOLD",
    "MEMORY_TOKEN_BUDGET",
)


@lru_cache(maxsize=8)
def _cached_retrieval_pipeline(values: tuple) -> RetrievalPipeline:
    (
        mmr_lambda,
        mmr_candidate_top_k,
        mmr_final_top_k,
        mmr_duplicate_threshold,
        memory_token_budget,
    ) = values
    return RetrievalPipeline(PipelineConfig(
        mmr_lambda=mmr_lambda,
        mmr_candidate_top_k=mmr_candidate_top_k,
        mmr_final_top_k=mmr_final_top_k,
        mmr_duplicate_threshold=mmr_duplicate_threshold,
        half_life_days=environment.AGENT_SHORT_TERM_HALF_LIFE_DAYS,
        w_agent_short_term=environment.W_AGENT_SHORT_TERM,
        w_external=environment.W_EXTERNAL,
        token_budget=memory_token_budget,
    ))


def _retrieval_pipeline() -> RetrievalPipeline:
    snapshot = get_config_snapshot()
    values = tuple(snapshot.get(key) for key in _MANAGED_PIPELINE_KEYS)
    return _cached_retrieval_pipeline(values)



def _trace_result(item):
    record_id = getattr(item, "memory_id", None) or getattr(item, "external_id", None) or getattr(item, "id", "")
    return {"id": str(record_id), "score": item.score, "content": memory_text(item.content)}

def _authorized_search_results(request: MemorySearchRequest, raw_hits: list[dict]) -> list[MemorySearchResult]:
    threshold = request.threshold if request.threshold is not None else MemoryRetrievalPolicy.DEFAULT_THRESHOLD
    candidates = {}
    for hit in raw_hits:
        try:
            memory_id, score = int(hit["memory_id"]), float(hit["score"])
        except (KeyError, TypeError, ValueError):
            continue
        if score >= threshold:
            candidates.setdefault(memory_id, (score, hit.get("metadata") or {}))
    with memory_span("memory.presearch.postgresql_recheck") as span:
        memory_payload(span, input_value={"threshold": threshold, "ranked_hits": memory_sample(
            raw_hits, lambda hit: {"id": hit.get("memory_id"), "score": hit.get("score")},
        )})
        records = read_prompt_memory_hits(request, list(candidates))
        results = [
            MemorySearchResult(
                memory_id=memory_id, content=records[memory_id]["content"], score=score, layer=MemoryLayer.AGENT,
                metadata={**metadata, **{
                    key: records[memory_id].get(key)
                    for key in ("status", "memory_type", "concept_tags")
                }},
            )
            for memory_id, (score, metadata) in candidates.items() if memory_id in records
        ]
        memory_facts(span, score_threshold=threshold, input_count=len(raw_hits),
                     above_threshold_count=len(candidates), authorized_count=len(results),
                     authorized_ids=[str(item.memory_id) for item in results[:TRACE_DETAIL_LIMIT]])
        if memory_payload_enabled(span):
            memory_payload(span, output_value={
                "authorized": memory_sample(results, lambda item: {"id": str(item.memory_id), "score": item.score}),
                "excluded_before_recheck_count": len(raw_hits) - len(candidates),
                "no_longer_eligible": memory_sample(
                    [memory_id for memory_id in candidates if memory_id not in records], str,
                ),
            })
    with trace_phase("memory.presearch.local_candidates") as local:
        local.set_output(memory_sample(results, _trace_result))
    return results


async def _vector_search(request: MemorySearchRequest, actor: ServicePrincipal, deadline: float):
    if not request.query:
        return []
    with memory_span("memory.presearch.local") as span:
        with memory_span("memory.presearch.postgresql_eligible") as eligible_span:
            memory_payload(eligible_span, input_value={"agent_id": request.agent_id, "layer": "agent",
                            "memory_type": "short_term", "status": "active", "deleted": False})
            ids = await optional_memory_io(
                "prompt-memory-eligible-ids", read_active_agent_memory_ids, request, deadline=deadline,
            )
            memory_facts(eligible_span, count=len(ids) if ids is not None else None,
                         outcome="unavailable" if ids is None else "read")
            samples = ids[:TRACE_PAYLOAD_ITEMS] if ids else []
            memory_payload(eligible_span, output_value={
                "outcome": "unavailable" if ids is None else "read",
                "eligible_count": len(ids) if ids is not None else None,
                "eligible_sample": [{"id": memory_id} for memory_id in samples],
                "sampled": bool(ids and len(ids) > len(samples)),
            })
        if not ids:
            memory_facts(span, outcome="unavailable" if ids is None else "no_active_records")
            memory_payload(span, output_value={"outcome": "unavailable" if ids is None else "no_active_records"})
            return None if ids is None else []

        memory_payload(span, input_value={"eligible_ids": memory_sample(ids, str), "top_k": request.top_k})
        with memory_span("memory.presearch.embedding") as embedding_span:
            memory_payload(embedding_span, input_value={"query": memory_text(request.query)})
            model = await optional_memory_io(
                "prompt-memory-embedding-binding", _load_embedding, actor.tenant_id, deadline=deadline,
            )
            if model is None:
                memory_facts(embedding_span, outcome="no_binding_or_unavailable")
                memory_payload(embedding_span, output_value={"outcome": "no_binding_or_unavailable"})
                memory_facts(span, outcome="embedding_unavailable")
                return None
            service = get_memory_store_service()
            vector = await service.embed_text(request.query, model, actor, deadline)
            memory_facts(embedding_span, model_id=model.model_id, dimensions=len(vector or ()),
                         outcome="embedded" if vector is not None else "unavailable")
            memory_payload(embedding_span, output_value={"model_id": model.model_id,
                           "dimensions": len(vector or ()), "outcome": "embedded" if vector is not None else "unavailable"})
        if vector is None:
            memory_facts(span, outcome="embedding_unavailable")
            return None

        def lookup():
            remaining = remaining_time(deadline)
            if remaining <= 0:
                raise TimeoutError
            with memory_span("memory.presearch.elasticsearch") as es_span:
                memory_payload(es_span, input_value={"index": model.get_index_name(), "top_k": request.top_k,
                               "eligible_ids": memory_sample(ids, str), "dimensions": len(vector)})
                hits = service.index_service.search_similar(
                    index_name=model.get_index_name(), embedding=vector,
                    tenant_id=request.tenant_id, user_id=request.user_id, agent_id=request.agent_id,
                    conversation_id=request.conversation_id, top_k=request.top_k, eligible_ids=ids,
                    request_timeout=remaining,
                )
                memory_facts(es_span, index=model.get_index_name(), eligible_count=len(ids),
                             top_k=request.top_k, hit_count=len(hits),
                             hit_ids=[str(hit.get("memory_id")) for hit in hits[:TRACE_DETAIL_LIMIT]])
                if es_span is not None and es_span.is_recording():
                    memory_payload(es_span, output_value={"ranked_hits": memory_sample(
                        hits, lambda hit: {"id": hit.get("memory_id"), "score": hit.get("score")},
                    )})
                    for hit in hits[:TRACE_DETAIL_LIMIT]:
                        score = hit.get("score")
                        if isinstance(score, (int, float)):
                            es_span.add_event("memory.vector_hit", {
                                "memory.record_id": str(hit.get("memory_id")), "memory.score": score,
                            })
            return _authorized_search_results(request, hits)

        results = await optional_memory_io("prompt-memory-vector", lookup, deadline=deadline)
        memory_facts(span, outcome="unavailable" if results is None else "searched",
                     authorized_count=len(results) if results is not None else None)
        if memory_payload_enabled(span):
            memory_payload(span, output_value={"outcome": "unavailable" if results is None else "searched",
                           "authorized": memory_sample(results or [], lambda item: {"id": str(item.memory_id), "score": item.score})})
        return results


def _search_external(request: MemorySearchRequest, top_k: int, deadline: float):
    with memory_span("memory.presearch.external") as span, trace_phase("memory.external_search", input_value={"query": request.query, "top_k": top_k}) as phase:
        memory_payload(span, input_value={"query": memory_text(request.query), "top_k": top_k})
        results = asyncio.run(external_memory_provider().search_all_enabled(
            tenant_id=request.tenant_id, request=request.model_copy(update={"top_k": top_k}),
            limit=top_k, deadline=deadline,
        ))
        phase.set_output(results)
        memory_facts(span, returned_count=len(results), top_k=top_k)
        items = [
            ExternalMemoryItem(
                id=str(result.memory_id or result.external_id or ""), content=result.content,
                score=result.score, provider=result.source or "external", metadata=result.metadata or {},
            )
            for result in results
        ]
        if memory_payload_enabled(span):
            memory_payload(span, output_value={"results": memory_sample(items, lambda item: {"id": item.id, "score": item.score})})
        return items


def _record_selected_hits(request, local, context):
    selected = {item.memory_id for item in context.agent_short_term if not item.is_external}
    results = [item for item in local if item.memory_id in selected]
    if results:
        try:
            manager = get_current_thread_manager() or get_default_thread_manager()
            manager.submit(
                "memory-write", ManagedTaskSpec(task_name="prompt-memory-recall", owner="memory"),
                record_prompt_memory_hits, request, results,
            )
        except Exception as exc:  # noqa: BLE001 - recall statistics are optional
            logger.warning("event=memory_recall_hits_skipped error_type=%s", type(exc).__name__)


async def prepare_prompt_memory(
    actor: ServicePrincipal, agent_id: int, version: int, conversation_id: int, query: str, *, deadline: float,
    new_conversation: bool = False, run_id: str | None = None,
) -> PromptMemory | None:
    with memory_span("memory.presearch", **{
        "memory.agent_id": agent_id, "memory.agent_version": version,
        "memory.conversation_id": conversation_id, "memory.new_conversation": new_conversation,
    }) as span:
        memory_payload(span, input_value={"query": memory_text(query), "agent_id": agent_id,
                       "conversation_id": conversation_id})
        if span is not None and run_id:
            span.set_attribute("nexent.agent_run_id", run_id)
        settings = await optional_memory_io(
            "prompt-memory-settings", read_prompt_memory_settings,
            actor.tenant_id, actor.user_id, agent_id, version, None if new_conversation else conversation_id, deadline=deadline,
        )
        if settings is None:
            memory_facts(span, outcome="settings_denied_or_unavailable")
            memory_payload(span, output_value={"outcome": "settings_denied_or_unavailable"})
            return None
        memory_facts(span, long_term_count=len(settings.long_term_items))
        request = MemorySearchRequest(
            query=query, tenant_id=actor.tenant_id, user_id=actor.user_id, agent_id=str(agent_id),
            conversation_id=str(conversation_id), layers=[MemoryLayer.AGENT],
        )
        with trace_phase("memory.presearch", input_value={"query": query, "top_k": request.top_k}) as phase:
            local, external = await asyncio.gather(
                _vector_search(request, actor, deadline),
                optional_memory_io(
                    "prompt-memory-external", _search_external, request, settings.external_top_k, deadline - 0.05,
                    deadline=deadline,
                ) if query else asyncio.sleep(0, result=[]),
            )
            local_hits = []
            external_hits = []
            if local or external:
                try:
                    context = _retrieval_pipeline().run(
                        internal_results=local or [], query=query, external_results=external or [],
                    ).into_memory_search_context()
                    _record_selected_hits(request, local or [], context)
                    result = SearchMemoryTool().format_search_context(context, external)
                    internal = context.agent_short_term
                    local_hits = [
                        PreparedMemoryHit(record_id=item.memory_id, score=item.score)
                        for item in internal if item.memory_id is not None
                    ]
                    remaining = PREPARED_MEMORY_RESULT_LIMIT
                    for item in context.external if local_hits else ():
                        external_hits.append(PreparedExternalMemoryHit(
                            content=item.content[:remaining], score=item.score, source=getattr(item, "source", "n/a"),
                        ))
                        remaining -= len(item.content)
                        if remaining <= 0:
                            break
                    if memory_payload_enabled(span):
                        memory_payload(span, output_value={
                            "short_term": memory_sample(internal, _trace_result),
                            "external": memory_sample(context.external, _trace_result),
                            "long_term": memory_sample(settings.long_term_items, lambda item: {
                                "id": item.get("version_id"), "scope": item.get("scope"),
                                "content": memory_text(item["memory"]),
                            }),
                        })
                    memory_facts(span, selected_count=len(internal) + len(context.external),
                                 selected_external_count=len(context.external),
                                 selected_ids=[str(item.memory_id) for item in internal[:TRACE_DETAIL_LIMIT]],
                                 selected_scores=[float(item.score) for item in internal[:TRACE_DETAIL_LIMIT]])
                except Exception as exc:  # noqa: BLE001 - preserve long-term context on ranking failure
                    logger.warning("event=memory_context_selection_failed error_type=%s", type(exc).__name__)
                    memory_facts(span, outcome="ranking_failed")
                    return PromptMemory(settings.long_term_items, None)
            elif local is None:
                result = MEMORY_SEARCH_VECTOR_UNAVAILABLE
            else:
                result = MEMORY_SEARCH_EMPTY
            if not (local or external) and memory_payload_enabled(span):
                memory_payload(span, output_value={
                    "result": result,
                    "long_term": memory_sample(settings.long_term_items, lambda item: {
                        "id": item.get("version_id"), "scope": item.get("scope"),
                        "content": memory_text(item["memory"]),
                    }),
                })
            phase.set_output(result)
            memory_facts(span, outcome="selected" if local or external else
                         "vector_unavailable" if local is None else "no_relevant_records",
                         local_candidate_count=len(local or ()), external_candidate_count=len(external or ()))
        return PromptMemory(settings.long_term_items, PreparedMemorySearch(
            query=query, result=result[:PREPARED_MEMORY_RESULT_LIMIT], local_hits=local_hits, external_hits=external_hits,
        ))


async def prepare_snapshot_memory(
    snapshot: PreparedAgentRun, actor: ServicePrincipal, *, new_conversation: bool = False,
) -> PreparedAgentRun:
    """Add authorized Memory context to each exact Agent version in the snapshot."""
    deadline = memory_deadline()

    async def prepare_resource(resource: AgentResource):
        memory, *children = await asyncio.gather(
            prepare_prompt_memory(
                actor, resource.agent_id, resource.version_no, snapshot.conversation_id, snapshot.input.query,
                deadline=deadline, new_conversation=new_conversation, run_id=snapshot.run_id,
            ),
            *(prepare_resource(child) for child in resource.subagents),
        )
        if memory is None:
            return resource.model_copy(update={"subagents": [child for child, _ in children]}), False
        options = resource.evaluation_options or EvaluationAgentOptions()
        context = list(options.context_items or [])
        items = list(memory.long_term_items)
        search = memory.search
        if search is not None:
            if search.local_hits:
                # Runtime loads the selected bodies again just before prompt assembly.
                search = search.model_copy(update={"result": ""})
            elif search.result.startswith("Found "):
                items.append({"memory": search.result, "memory_level": "agent"})
        store_description_en, store_description_zh = system_tool_description(
            read_system_tool_descriptions(actor.tenant_id), STORE_MEMORY_TOOL,
        )
        store = build_store_memory_tool(
            None, description=store_description_en, description_zh=store_description_zh,
        )
        prompt_tools = filter_agent_prompt_tools([store], options.prompt_tool_policy_snapshot)
        if should_enable_memory_tool_policy(prompt_tools):
            context.append(AgentPromptComposer.memory_tool_policy_item(snapshot.language).model_dump(mode="json"))
            context.append(AgentPromptComposer.tool_context_item(
                store.name, store, snapshot.language, bool(resource.subagents or resource.external_a2a),
            ).model_dump(mode="json"))
        context.extend(
            item.model_dump(mode="json") for item in AgentPromptComposer.memory_context_items(
                items, snapshot.input.query, snapshot.language,
            )
        )
        return resource.model_copy(update={
            "subagents": [child for child, _ in children],
            "tools": [*resource.tools, ToolBinding(tool_id=STORE_MEMORY_TOOL, version="1")],
            "memory_search": search,
            "evaluation_options": options.model_copy(update={"context_items": context}),
        }), True

    resource, enabled = await prepare_resource(snapshot.resource)
    return snapshot.model_copy(update={"resource": resource, "memory_enabled": True if enabled else None})
