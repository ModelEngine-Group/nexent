# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from agentos.protocol import (
    AgentResource,
    EvaluationAgentOptions,
    ModelBindings,
    PreparedAgentRun,
    PreparedExternalMemoryHit,
    PreparedMemoryHit,
    PreparedMemorySearch,
    RunInput,
    RunModelBinding,
)
from nexent.memory.models import MemorySearchRequest, MemorySearchResult
from opentelemetry.trace import StatusCode
from plugins.memory import telemetry
from runtime.agentos.memory import preparation
from runtime.agentos.prepared import evaluation as prepared_evaluation, memory as prepared_memory
from contracts.constants import environment
from nexent.core.agents.prompt import AgentPromptComposer
from test.backend.app.test_agentos_prepared_evaluation import evaluation_payload, model_record

from agentos.identity import ServicePrincipal
from contracts.system.settings_catalog import DEFAULT_CATALOG
from infrastructure.rdb.memory_prompt import PromptMemorySettings
from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS
from test.common.memory_trace import memory_trace

ACTOR = ServicePrincipal("actor", "tenant")


@pytest.fixture(autouse=True)
def _system_configuration_snapshot(monkeypatch):
    snapshot = DEFAULT_CATALOG.build_snapshot(EXPECTED_DEFAULTS)
    monkeypatch.setattr(preparation, "get_config_snapshot", lambda: snapshot)
    monkeypatch.setattr(prepared_evaluation, "get_config_snapshot", lambda: snapshot)


def test_retrieval_pipeline_rebuilds_from_the_current_snapshot(mocker):
    initial = DEFAULT_CATALOG.build_snapshot(EXPECTED_DEFAULTS)
    changed = DEFAULT_CATALOG.build_snapshot(
        {
            **EXPECTED_DEFAULTS,
            "MMR_LAMBDA": 0.2,
            "MMR_CANDIDATE_TOP_K": 12,
            "MMR_FINAL_TOP_K": 6,
            "MMR_DUPLICATE_THRESHOLD": 0.8,
            "MEMORY_TOKEN_BUDGET": 4096,
        }
    )
    unrelated = DEFAULT_CATALOG.build_snapshot(
        {
            **EXPECTED_DEFAULTS,
            "MMR_LAMBDA": 0.2,
            "MMR_CANDIDATE_TOP_K": 12,
            "MMR_FINAL_TOP_K": 6,
            "MMR_DUPLICATE_THRESHOLD": 0.8,
            "MEMORY_TOKEN_BUDGET": 4096,
            "MAX_TENANT_COUNT": 7,
        }
    )
    mocker.patch.object(
        preparation,
        "get_config_snapshot",
        side_effect=[initial, initial, changed, unrelated, unrelated],
    )
    preparation._cached_retrieval_pipeline.cache_clear()

    first = preparation._retrieval_pipeline()
    assert preparation._retrieval_pipeline() is first

    rebuilt = preparation._retrieval_pipeline()
    assert rebuilt is not first
    assert rebuilt._mmr.mmr_lambda == 0.2
    assert rebuilt._mmr.mmr_candidate_top_k == 12
    assert rebuilt._mmr.mmr_final_k == 6
    assert rebuilt._mmr.mmr_duplicate_threshold == 0.8
    assert rebuilt._budget.token_budget == 4096
    assert preparation._retrieval_pipeline() is rebuilt


def _managed_pipeline_values(pipeline):
    return {
        "MMR_LAMBDA": pipeline._mmr.mmr_lambda,
        "MMR_CANDIDATE_TOP_K": pipeline._mmr.mmr_candidate_top_k,
        "MMR_FINAL_TOP_K": pipeline._mmr.mmr_final_k,
        "MMR_DUPLICATE_THRESHOLD": pipeline._mmr.mmr_duplicate_threshold,
        "MEMORY_TOKEN_BUDGET": pipeline._budget.token_budget,
    }


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("MMR_LAMBDA", 0.2),
        ("MMR_CANDIDATE_TOP_K", 12),
        ("MMR_FINAL_TOP_K", 6),
        ("MMR_DUPLICATE_THRESHOLD", 0.8),
        ("MEMORY_TOKEN_BUDGET", 4096),
    ],
)
def test_retrieval_pipeline_rebuilds_when_each_managed_key_changes(mocker, key, value):
    initial = DEFAULT_CATALOG.build_snapshot(EXPECTED_DEFAULTS)
    changed = DEFAULT_CATALOG.build_snapshot({**EXPECTED_DEFAULTS, key: value})
    mocker.patch.object(
        preparation,
        "get_config_snapshot",
        side_effect=[initial, changed],
    )
    preparation._cached_retrieval_pipeline.cache_clear()

    first = preparation._retrieval_pipeline()
    rebuilt = preparation._retrieval_pipeline()

    assert rebuilt is not first
    values = _managed_pipeline_values(rebuilt)
    assert values[key] == value
    for other_key, default in EXPECTED_DEFAULTS.items():
        if other_key in values and other_key != key:
            assert values[other_key] == default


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
            PreparedMemorySearch(query="prompt", result="Found one memory", local_hits=[
                PreparedMemoryHit(record_id=7, score=0.9),
            ]),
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
    assert "memory:1" not in contextual
    assert enriched.resource.memory_search.result == ""
    assert enriched.resource.memory_search.local_hits[0].record_id == 7
    assert contextual["tool:store_memory"]["type"] == "tool"
    assert enriched.resource.subagents == [child]
    assert snapshot.resource.tools == []


@pytest.mark.parametrize("remaining,legacy", [({8, 3}, False), (set(), False), (None, False), (None, True)])
def test_run_prompt_and_observer_only_include_still_active_selected_memories(mocker, tmp_path, remaining, legacy):
    raw = evaluation_payload()
    raw.update(run_id="a" * 32, conversation_id=42)
    snapshot = PreparedAgentRun.model_validate(raw)
    search = (
        PreparedMemorySearch(query="question", result="Found stale private text")
        if legacy else PreparedMemorySearch(
            query="question", result="",
            local_hits=[PreparedMemoryHit(record_id=i, score=0.9) for i in (8, 1, 3)],
            external_hits=[PreparedExternalMemoryHit(content="external memory", score=0.8, source="external")],
        )
    )
    items = [{"memory": "long-term memory", "scope": "user", "memory_level": "user"}]
    if legacy:
        items.append({"memory": search.result, "memory_level": "agent"})
    resource = snapshot.resource.model_copy(update={
        "memory_search": search,
        "evaluation_options": EvaluationAgentOptions(context_items=[
            item.model_dump(mode="json") for item in AgentPromptComposer.memory_context_items(items, "question", "en")
        ]),
    })
    snapshot = PreparedAgentRun.model_validate_json(snapshot.model_copy(update={"resource": resource}).model_dump_json())
    mocker.patch.object(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path))
    mocker.patch.object(prepared_evaluation, "get_model_by_model_id", return_value=model_record())
    mocker.patch.object(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
    mocker.patch.object(prepared_evaluation, "get_coordinator", return_value=None)
    mocker.patch("runtime.model.parameters.read_agent_model_overrides", return_value={})
    read = mocker.patch.object(prepared_memory, "optional_memory_io", return_value=(
        {i: {"content": f"active memory {i}"} for i in sorted(remaining)} if remaining is not None else None
    ))

    run = prepared_evaluation.prepare_run_snapshot(snapshot, ServicePrincipal("user-a", "tenant-a"))

    memories = [item.content["memory"] for item in run.context_input.items if item.type == "memory"]
    assert memories[0] == "long-term memory"
    result = run.agent_config.pre_run_tool_events[1]["content"]
    if legacy:
        read.assert_not_awaited()
        assert memories == ["long-term memory"]
        assert result == "No relevant memories found."
    else:
        _, _, request, ids = read.await_args.args
        assert (request.tenant_id, request.user_id, request.agent_id, ids) == ("tenant-a", "user-a", "7", [8, 1, 3])
        assert memories == ["long-term memory", result]
        assert "external memory" in result
        if remaining:
            assert result.index("active memory 8") < result.index("active memory 3")
        else:
            assert "Agent Short-term Memory" not in result
        assert "active memory 1" not in result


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
async def test_empty_scope_exports_correlated_presearch_without_query_text(mocker, memory_trace):
    mocker.patch("plugins.memory.telemetry.environment.MONITORING_TRACE_CONTENT_MODE", "metrics")

    async def optional(name, fn, *args, deadline):
        if name == "prompt-memory-settings":
            return PromptMemorySettings(long_term_items=[], external_top_k=1)
        return []

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    store = mocker.patch.object(preparation, "get_memory_store_service")
    await preparation.prepare_prompt_memory(
        ACTOR, 7, 1, 42, "private test prompt", deadline=10, run_id="example-run",
    )

    spans = memory_trace()
    assert spans["memory.presearch"].attributes["nexent.agent_run_id"] == "example-run"
    assert spans["memory.presearch.local"].attributes["memory.outcome"] == "no_active_records"
    assert spans["memory.presearch.postgresql_eligible"].attributes["memory.count"] == 0
    assert spans["memory.presearch.local"].parent == spans["memory.presearch"].context
    assert all("private test prompt" not in str(span.attributes) for span in spans.values())
    store.assert_not_called()

@pytest.mark.asyncio
@pytest.mark.parametrize("capture_local", [False, True])
async def test_eligible_trace_reuses_business_ids_even_with_local_capture(mocker, memory_trace, capture_local):
    mocker.patch("nexent.monitor.phase_capture._manager", return_value=SimpleNamespace(
        is_enabled=True, _config=SimpleNamespace(capture_local_traces=capture_local),
    ))
    reads = []

    async def optional(name, fn, *args, deadline):
        reads.append(name)
        if name == "prompt-memory-eligible-ids":
            return [1, 2]
        return None

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    request = MemorySearchRequest(query="prompt", tenant_id="tenant", user_id="actor", agent_id="7")
    assert await preparation._vector_search(request, ACTOR, 10) is None

    spans = memory_trace()
    span = spans["memory.presearch.postgresql_eligible"]
    assert json.loads(span.attributes["input.value"])["status"] == "active"
    output = json.loads(span.attributes["output.value"])
    assert output["eligible_count"] == 2
    assert output["eligible_sample"] == [{"id": 1}, {"id": 2}]
    assert reads == ["prompt-memory-eligible-ids", "prompt-memory-embedding-binding"]
    assert not any(name.endswith("eligible_preview") for name in spans)
    assert span.attributes["output.mime_type"] == "application/json"


@pytest.mark.asyncio
async def test_presearch_trace_distinguishes_rechecked_local_external_and_long_term(mocker, memory_trace):
    settings = PromptMemorySettings(
        long_term_items=[{"memory": "Prefers working near a window", "version_id": 22, "scope": "user"}],
        external_top_k=2,
    )
    model = SimpleNamespace(model_id=3, get_index_name=lambda: "memory-index")
    hits = [
        {"memory_id": 7, "score": 0.95, "content": "Stale index text"},
        {"memory_id": 8, "score": 0.8, "content": "Just disabled"},
        {"memory_id": 9, "score": 0.2},
    ]
    store = SimpleNamespace(
        embed_text=AsyncMock(return_value=[1.0, 0.0]),
        index_service=SimpleNamespace(search_similar=MagicMock(return_value=hits)),
    )
    external = AsyncMock(return_value=[SimpleNamespace(
        memory_id=None, external_id="external-fixture", content="Prefers a desk lamp", score=0.9,
        source="test-provider", metadata={},
    )])

    async def optional(name, fn, *args, deadline):
        return await asyncio.to_thread(fn, *args)

    def current_records(request, ids):
        assert request.tenant_id == ACTOR.tenant_id
        return {i: {"content": "Prefers natural light", "status": "active",
                    "memory_type": "short_term", "concept_tags": []} for i in ids if i == 7}

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    mocker.patch.object(preparation, "read_prompt_memory_settings", return_value=settings)
    mocker.patch.object(preparation, "read_active_agent_memory_ids", return_value=[7, 8])
    mocker.patch.object(preparation, "read_prompt_memory_hits", side_effect=current_records)
    mocker.patch.object(preparation, "_load_embedding", return_value=model)
    mocker.patch.object(preparation, "remaining_time", return_value=0.5)
    mocker.patch.object(preparation, "get_memory_store_service", return_value=store)
    mocker.patch.object(preparation, "external_memory_provider",
                        return_value=SimpleNamespace(search_all_enabled=external))
    manager = mocker.patch.object(preparation, "get_current_thread_manager", return_value=MagicMock())

    result = await preparation.prepare_prompt_memory(ACTOR, 7, 4, 42, "preferred natural light", deadline=10)

    assert result.long_term_items == settings.long_term_items
    assert "Prefers natural light" in result.search.result
    assert "Just disabled" not in result.search.result
    assert [item.record_id for item in result.search.local_hits] == [7]
    assert "Prefers a desk lamp" in [item.content for item in result.search.external_hits]
    assert len(result.search.external_hits) == result.search.result.count("Prefers a desk lamp")
    manager.return_value.submit.assert_called_once()
    assert [item.memory_id for item in manager.return_value.submit.call_args.args[-1]] == [7]
    assert store.index_service.search_similar.call_args.kwargs["eligible_ids"] == [7, 8]
    external.assert_awaited_once()
    assert external.call_args.kwargs["request"].top_k == 2

    spans = memory_trace()
    assert json.loads(spans["memory.presearch.embedding"].attributes["output.value"])["dimensions"] == 2
    es = spans["memory.presearch.elasticsearch"]
    assert [event.attributes["memory.record_id"] for event in es.events] == ["7", "8", "9"]
    recheck = json.loads(spans["memory.presearch.postgresql_recheck"].attributes["output.value"])
    assert recheck["no_longer_eligible"]["sample"] == ["8"]
    assert recheck["excluded_before_recheck_count"] == 1
    assert recheck["authorized"]["sample"] == [{"id": "7", "score": 0.95}]
    output = json.loads(spans["memory.presearch"].attributes["output.value"])
    assert output["long_term"]["sample"][0]["id"] == 22
    assert output["short_term"]["sample"][0]["id"] == "7"
    assert output["external"]["sample"][0]["id"] == "external-fixture"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["embedding", "expired"])
async def test_unavailable_vector_skips_elasticsearch_and_records_outcome(mocker, memory_trace, failure):
    request = MemorySearchRequest(query="question", tenant_id="tenant", user_id="actor", agent_id="7")
    model = SimpleNamespace(model_id=3)
    store = SimpleNamespace(
        embed_text=AsyncMock(return_value=None if failure == "embedding" else [1.0]),
        index_service=MagicMock(),
    )

    async def optional(name, fn, *args, deadline):
        try:
            return fn(*args)
        except TimeoutError:
            return None

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    mocker.patch.object(preparation, "read_active_agent_memory_ids", return_value=[7])
    mocker.patch.object(preparation, "read_prompt_memory_hits", return_value={})
    mocker.patch.object(preparation, "_load_embedding", return_value=model)
    mocker.patch.object(preparation, "remaining_time", return_value=0)
    mocker.patch.object(preparation, "get_memory_store_service", return_value=store)

    assert await preparation._vector_search(request, ACTOR, 10) is None
    store.index_service.search_similar.assert_not_called()
    outcome = "embedding_unavailable" if failure == "embedding" else "unavailable"
    assert memory_trace()["memory.presearch.local"].attributes["memory.outcome"] == outcome


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["settings", "ranking", "empty"])
async def test_presearch_degrades_without_discarding_authorized_long_term(mocker, memory_trace, failure):
    settings = PromptMemorySettings(
        long_term_items=[{"memory": "Prefers natural light", "version_id": 22, "scope": "user"}],
        external_top_k=1,
    )

    async def optional(name, fn, *args, deadline):
        if name == "prompt-memory-settings":
            return settings if failure != "settings" else None
        return []

    mocker.patch.object(preparation, "optional_memory_io", side_effect=optional)
    mocker.patch.object(preparation, "_vector_search", return_value=[
        MemorySearchResult(memory_id=7, content="local", score=0.9, layer="agent")
    ] if failure == "ranking" else [])
    rank = mocker.patch.object(preparation, "_retrieval_pipeline")
    rank.return_value.run.side_effect = RuntimeError("ranking unavailable")

    result = await preparation.prepare_prompt_memory(ACTOR, 7, 4, 42, "question", deadline=10)
    span = memory_trace()["memory.presearch"]
    if failure == "settings":
        assert result is None
        assert span.attributes["memory.outcome"] == "settings_denied_or_unavailable"
        rank.assert_not_called()
    else:
        assert result.long_term_items == settings.long_term_items
        if failure == "ranking":
            assert result.search is None
            assert span.attributes["memory.outcome"] == "ranking_failed"
        else:
            assert result.search.result == "No relevant memories found."
            assert json.loads(span.attributes["output.value"])["long_term"]["sample"][0]["id"] == 22
            rank.assert_not_called()



def test_memory_span_reports_failure_without_recording_exception_text(memory_trace):
    with pytest.raises(RuntimeError, match="fixture memory content"):
        with telemetry.memory_span("memory.failed"):
            raise RuntimeError("fixture memory content")

    span = memory_trace()["memory.failed"]
    assert span.status.status_code is StatusCode.ERROR
    assert span.attributes["error.type"] == "RuntimeError"
    assert span.status.description is None
    assert not span.events


def test_memory_trace_keeps_safe_input_when_output_cannot_be_serialized(memory_trace):
    content = "x" * (telemetry.TRACE_TEXT_CHARS + 10)
    with telemetry.memory_span("memory.preview") as span:
        telemetry.memory_payload(
            span,
            input_value={"content": telemetry.memory_text(content), "api_key": "fixture secret"},
            output_value={1: "invalid non-string key"},
        )

    attributes = memory_trace()["memory.preview"].attributes
    assert json.loads(attributes["input.value"]) == {
        "content": "x" * telemetry.TRACE_TEXT_CHARS + "…",
    }
    assert "output.value" not in attributes
    assert attributes["memory.payload_unavailable"] is True
