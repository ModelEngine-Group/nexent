# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise Agent configuration, independent recall lanes and observer events."""

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from contracts.system.settings_catalog import DEFAULT_CATALOG
from management.services.agent.preparation import compiler as mod
from nexent.core.models.capacity_budget import CapacityReservePolicy
from plugins.memory import io
from test.backend.app.test_agentos_prepared_evaluation import model_record


def _minimal_agent_info():
    return {
        'name': 'mem-presearch-agent',
        'description': 'memory presearch test agent',
        'model_ids': [],
        'max_steps': 15,
        'requested_output_tokens': None,
        'provide_run_summary': False,
        'allow_chat_metadata': False,
        'enable_context_manager': False,
        'sandbox_policy': None,
        'context_policy': None,
        'verification_config': {},
    }


@pytest.mark.case_id("AGT-AUTO-BCDD880DF58AECED")
@pytest.mark.stage("D3")
@pytest.mark.asyncio
@pytest.mark.parametrize("query,failed", [("hello memory", False), ("hello memory", True), ("", False)])
async def test_memory_presearch_run_blocking_and_provider_degradation(monkeypatch, caplog, query, failed):
    snapshot = DEFAULT_CATALOG.build_snapshot(DEFAULT_CATALOG.defaults)
    monkeypatch.setattr(mod, "get_config_snapshot", lambda: snapshot)
    monkeypatch.setattr(mod, 'search_agent_info_by_agent_id', lambda **kwargs: _minimal_agent_info())
    monkeypatch.setattr(mod, 'query_sub_agent_relations', lambda **kwargs: [])

    async def _no_tools(*args, **kwargs):
        return []

    monkeypatch.setattr(mod, 'create_tool_config_list', _no_tools)
    monkeypatch.setattr(mod, '_get_external_a2a_agents', lambda *args, **kwargs: [])
    monkeypatch.setattr(mod, '_get_skills_for_template', lambda *args, **kwargs: [])
    monkeypatch.setattr(mod, '_get_skill_script_tools', lambda *args, **kwargs: [])

    monkeypatch.setattr(mod, 'get_local_python_authorized_imports', lambda: [])

    def _memory_context(*args, **kwargs):
        return SimpleNamespace(
            user_config=SimpleNamespace(memory_switch=True, external_provider_top_k=5, disable_agent_ids=[], disable_user_agent_ids=[]),
            tenant_id='tenant-test',
            user_id='user-test',
            agent_id='agent-test',
        )

    monkeypatch.setattr(mod, 'build_memory_context', _memory_context)

    started = threading.Event()
    local_started = threading.Event()
    calls = []

    async def run(lane, spec, fn):
        calls.append((lane, spec.task_name, spec.owner))
        return await asyncio.to_thread(fn)

    async def external(**kwargs):
        started.set()
        assert local_started.wait(3)
        if failed:
            raise RuntimeError("provider offline")
        return [SimpleNamespace(memory_id=None, external_id="external", content="Desk lamp", score=0.92,
                                source="provider", metadata={})]

    async def vector(*args, **kwargs):
        local_started.set()
        assert started.wait(3), "External and local recall must overlap"
        return [SimpleNamespace(memory_id=7, content="Natural light", is_external=False)]

    manager = SimpleNamespace(run=run, submit=Mock())
    provider = SimpleNamespace(search_all_enabled=AsyncMock(side_effect=external))
    service = Mock()
    service.build_context = AsyncMock(return_value=SimpleNamespace(tenant_long_term=[], user_long_term=[]))
    service.retrieval_service.search = AsyncMock(side_effect=vector)
    service.pipeline.run.return_value.into_memory_search_context.return_value = SimpleNamespace(agent_short_term=[])
    tool = Mock()
    tool.format_search_context.return_value = "Found local memory"
    monkeypatch.setattr(io, "get_current_thread_manager", lambda: manager)
    monkeypatch.setattr(mod, "tenant_memory_enabled", lambda tenant: True)
    monkeypatch.setattr(mod, "_build_runtime_store_tool", lambda *a, **kw: None)
    monkeypatch.setattr(mod, "_create_fixed_search_memory_tool", lambda: tool)
    monkeypatch.setattr(mod, "get_memory_external_provider_service", lambda: provider)
    monkeypatch.setattr("management.services.memory.context.get_memory_context_service", lambda: service)
    monkeypatch.setattr("management.services.memory.records._resolve_tenant_embedding_model_info", lambda _: {})
    monkeypatch.setattr("management.services.memory.runtime_embedding.compute_runtime_embedding",
                        AsyncMock(return_value=[1.0]))
    monkeypatch.setattr(mod.tenant_config_manager, "get_model_config", Mock(return_value=model_record()))
    monkeypatch.setattr(mod, "read_tenant_context_policy", lambda _: None)
    monkeypatch.setattr(mod, "read_tenant_capacity_reserve_policy", Mock(return_value=CapacityReservePolicy()))
    config = await mod.create_agent_config(
        agent_id="agent-test", tenant_id="tenant-test", user_id="user-test", last_user_query=query,
        allow_memory_search=True, memory_query_deadline=time.monotonic() + 10,
    )
    assert config is not None and config.context_items and config.context_manager_config is not None
    service.build_context.assert_awaited_once()
    tool_event, log = config.pre_run_tool_events
    assert tool_event["tool_name"] == "search_memory"
    assert tool_event["tool_arguments"] == {"query": query, "top_k": 5}
    assert log["type"] == "execution_logs"
    for task in ("memory-vector-search", "memory-external-search", "memory-long-term"):
        assert ("memory-read", task, "memory") in calls
    if not query:
        provider.search_all_enabled.assert_not_awaited()
        assert log["content"] == "No relevant memories found."
        return
    provider.search_all_enabled.assert_awaited_once()
    args = provider.search_all_enabled.await_args.kwargs
    assert args["tenant_id"] == "tenant-test" and args["request"].query == query and args["limit"] == 5
    assert log["content"] == "Found local memory"
    assert service.pipeline.run.call_args.kwargs["internal_results"][0].memory_id == 7
    external_results = tool.format_search_context.call_args.args[1]
    if failed:
        assert external_results is None
        assert "event=memory_operation_degraded operation=memory-external-search" in caplog.text
    else:
        assert [hit.content for hit in external_results] == ["Desk lamp"]
