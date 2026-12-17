# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from contracts.agentos import (
    AgentResource,
    ModelBindings,
    PreparedAgentRun,
    PreparedMemorySearch,
    RunInput,
    RunModelBinding,
)
from nexent.memory.models import MemorySearchRequest
from runtime.agentos import memory_preparation as preparation

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.memory_prompt import PromptMemorySettings

ACTOR = ServicePrincipal("actor", "tenant")


def test_vector_hits_are_rechecked_and_content_comes_from_postgres(mocker):
    query = MemorySearchRequest(query="prompt", tenant_id="tenant", user_id="actor", agent_id="7")
    read = mocker.patch.object(preparation, "read_prompt_memory_hits", return_value={
        3: {"content": "current content", "status": "active", "memory_type": "short_term", "concept_tags": []},
    })

    hits = preparation._authorized_search_results(query, [
        {"memory_id": 3, "score": 0.9, "content": "obsolete index text"},
        {"memory_id": 4, "score": 0.8, "content": "unowned"},
        {"memory_id": 5, "score": 0.2},
        {"memory_id": "invalid", "score": 0.9},
    ])

    read.assert_called_once_with(query, [3, 4])
    assert [(hit.memory_id, hit.content) for hit in hits] == [(3, "current content")]


@pytest.mark.asyncio
async def test_retrieval_deadline_preserves_long_term_context(mocker):
    long_term = [{"memory": "Tenant rule", "scope": "tenant", "memory_level": "tenant"}]
    settings = PromptMemorySettings(long_term_items=long_term, external_top_k=2)

    async def optional(name, fn, *args, deadline):
        return settings if name == "prompt-memory-settings" else None

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    mocker.patch.object(preparation, "_vector_search", return_value=None)
    result = await preparation.prepare_prompt_memory(ACTOR, 7, 4, 42, "prompt", deadline=1.0)

    assert result.long_term_items == long_term
    assert result.search.query == "prompt"
    assert result.search.result == "Vector memory unavailable. Continuing with other available context."


@pytest.mark.asyncio
async def test_snapshot_binds_memory_to_authorized_agent_versions_only(mocker):
    child = AgentResource(agent_id=8, version_no=2, name="child", description="", prompt_templates={})
    root = AgentResource(agent_id=7, version_no=4, name="root", description="", prompt_templates={}, subagents=[child])
    snapshot = PreparedAgentRun(
        mode="nexent", resource=root, models=ModelBindings(llm=RunModelBinding(model_id=1, alias="llm", revision="r")),
        input=RunInput(query="prompt"), conversation_id=42, run_id="a" * 32,
    )
    policy = mocker.patch.object(preparation, "prepare_prompt_memory", side_effect=[
        preparation.PromptMemory(
            [{"memory": "Rule", "memory_level": "tenant", "scope": "tenant", "version_id": 9}],
            PreparedMemorySearch(query="prompt", result="Found one memory"),
        ),
        None,
    ])

    enriched = await preparation.prepare_snapshot_memory(snapshot, ACTOR)

    assert [invocation.args for invocation in policy.await_args_list] == [
        (ACTOR, 7, 4, 42, "prompt"), (ACTOR, 8, 2, 42, "prompt"),
    ]
    assert enriched.memory_enabled is True
    assert [tool.tool_id for tool in enriched.resource.tools] == ["store_memory"]
    assert enriched.resource.memory_search.query == "prompt"
    contextual = {item["id"]: item for item in enriched.resource.evaluation_options.context_items}
    assert contextual["memory:0"]["content"]["memory"] == "Rule"
    assert contextual["memory:1"]["content"]["memory"] == "Found one memory"
    assert contextual["tool:store_memory"]["type"] == "tool"
    assert enriched.resource.subagents == [child]
    assert snapshot.resource.tools == []


@pytest.mark.asyncio
@pytest.mark.parametrize("eligible_ids", [[], [7]])
async def test_runtime_prefilters_vector_search_to_eligible_ids(mocker, eligible_ids):
    request = MemorySearchRequest(
        query="question", tenant_id="tenant", user_id="actor", agent_id="7", top_k=1,
    )
    model = MagicMock()
    store = SimpleNamespace(embed_text=AsyncMock(return_value=[1.0]), index_service=MagicMock())

    async def optional(name, fn, *args, deadline):
        if name == "prompt-memory-embedding-binding":
            return model
        return fn(*args)

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    mocker.patch.object(preparation, "remaining_time", return_value=0.5)
    mocker.patch.object(preparation, "get_memory_store_service", return_value=store)
    eligible = mocker.patch.object(preparation, "read_active_agent_memory_ids", return_value=eligible_ids)
    authorize = mocker.patch.object(preparation, "_authorized_search_results", return_value=[])

    assert await preparation._vector_search(request, ACTOR, 10.0) == []
    eligible.assert_called_once_with(request)
    if eligible_ids:
        assert store.index_service.search_similar.call_args.kwargs["eligible_ids"] == eligible_ids
        assert store.index_service.search_similar.call_args.kwargs["request_timeout"] == 0.5
        authorize.assert_called_once_with(request, store.index_service.search_similar.return_value)
    else:
        store.embed_text.assert_not_awaited()
        store.index_service.search_similar.assert_not_called()
        authorize.assert_not_called()


@pytest.mark.asyncio
async def test_pg_failure_is_unavailable_instead_of_an_empty_scope(mocker):
    request = MemorySearchRequest(query="prompt", tenant_id="tenant", user_id="actor", agent_id="7")
    mocker.patch.object(preparation, "optional_memory_io", return_value=None)
    store = mocker.patch.object(preparation, "get_memory_store_service")

    assert await preparation._vector_search(request, ACTOR, 10) is None
    store.assert_not_called()


@pytest.mark.asyncio
async def test_empty_scope_exports_correlated_presearch_without_query_text(mocker):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    mocker.patch("infrastructure.memory.telemetry.environment.MONITORING_TRACE_CONTENT_MODE", "metrics")
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    mocker.patch("infrastructure.memory.telemetry.get_monitoring_manager", return_value=SimpleNamespace(
        is_enabled=True, tracer=provider.get_tracer("memory-test"),
    ))

    async def optional(name, fn, *args, deadline):
        if name == "prompt-memory-settings":
            return PromptMemorySettings(long_term_items=[], external_top_k=1)
        return []

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    store = mocker.patch.object(preparation, "get_memory_store_service")
    await preparation.prepare_prompt_memory(
        ACTOR, 7, 1, 42, "private test prompt", deadline=10, run_id="example-run",
    )

    spans = {span.name: span for span in exporter.get_finished_spans()}
    assert spans["memory.presearch"].attributes["nexent.agent_run_id"] == "example-run"
    assert spans["memory.presearch.local"].attributes["memory.outcome"] == "no_active_records"
    assert spans["memory.presearch.postgresql_eligible"].attributes["memory.count"] == 0
    assert spans["memory.presearch.local"].parent == spans["memory.presearch"].context
    assert all("private test prompt" not in str(span.attributes) for span in spans.values())
    store.assert_not_called()
    provider.shutdown()

@pytest.mark.asyncio
async def test_eligible_payload_shows_only_scoped_preview_and_keeps_search_ids(mocker):
    import json

    from nexent.monitor.monitoring import get_monitoring_manager
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    manager = get_monitoring_manager()
    mocker.patch("infrastructure.memory.telemetry.get_monitoring_manager", return_value=SimpleNamespace(
        is_enabled=True, tracer=provider.get_tracer("memory-test"),
        build_openinference_attributes=manager.build_openinference_attributes,
    ))
    mocker.patch("infrastructure.memory.telemetry.environment.MONITORING_TRACE_CONTENT_MODE", "summary")

    async def optional(name, fn, *args, deadline):
        if name == "prompt-memory-eligible-ids":
            return [1, 2]
        if name == "prompt-memory-eligible-preview":
            return {1: {"content": '{"note": "lake sunrise", "password": "trace-test-secret"}'}}
        return None

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    request = MemorySearchRequest(query="prompt", tenant_id="tenant", user_id="actor", agent_id="7")
    assert await preparation._vector_search(request, ACTOR, 10) is None

    span = next(s for s in exporter.get_finished_spans() if s.name.endswith("postgresql_eligible"))
    assert json.loads(span.attributes["input.value"])["status"] == "active"
    output = json.loads(span.attributes["output.value"])
    assert output["eligible_count"] == 2
    assert output["eligible_sample"] == [
        {"id": 1, "content": '{"note": "lake sunrise"}'}, {"id": 2},
    ]
    assert "trace-test-secret" not in str(span.attributes)
    assert span.attributes["output.mime_type"] == "application/json"
    provider.shutdown()
