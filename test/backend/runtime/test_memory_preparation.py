# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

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
from infrastructure.system_configuration.catalog import DEFAULT_CATALOG
from test.backend.configuration.test_catalog import EXPECTED_DEFAULTS

ACTOR = ServicePrincipal("actor", "tenant")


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
