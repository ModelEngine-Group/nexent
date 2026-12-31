# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio

import pytest

from jiuwen_bridge_runtime import run_worker
from jiuwen_collaboration_runtime import run_collaboration
from jiuwen_context_runtime import context_database, run_context_scenario
from nexent.core.model_service.turn_usage import TurnMetrics


pytestmark = [pytest.mark.case_id("CHAT-TURN-METRICS-D3-001"), pytest.mark.stage("D3")]


@pytest.mark.parametrize("protocol", ["native", "text"])
@pytest.mark.parametrize("scenario", ["duplicate_usage", "normal"])
def test_real_jiuwen_provider_attempts(monkeypatch, protocol, scenario):
    collector = TurnMetrics("fixture-root")
    info, state, _ = asyncio.run(run_worker(
        monkeypatch, protocol, scenario,
        configure_run=lambda run: setattr(run, "turn_metrics", collector),
    ))
    assert info.run_result.status == "completed"
    assert len(state["requests"]) == 2
    summary = collector.finish()
    if scenario == "duplicate_usage":
        assert summary["usage"]["total_tokens"] == 10
        assert summary["usage"]["input_tokens"] == 6
        assert summary["usage"]["output_tokens"] == 4
        assert summary["usage"]["coverage"]["cache"] == "unknown"
    else:
        assert summary["usage"]["total_tokens"] is None
        assert summary["usage"]["coverage"]["total"] == "unknown"


@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
def test_real_cores_count_reported_http_retry(monkeypatch, core):
    collector = TurnMetrics("retry-root")
    info, state, _ = asyncio.run(run_worker(
        monkeypatch, "text", "turn_metrics_" + core, core=core,
        configure_run=lambda run: setattr(run, "turn_metrics", collector),
    ))
    assert info.attempt_outcome == "completed"
    assert len(state["requests"]) == 2
    usage = collector.finish()["usage"]
    assert usage["total_tokens"] == 17
    assert usage["input_tokens"] == 13
    assert usage["output_tokens"] == 4
    assert usage["coverage"]["total"] == "complete"
    assert usage["cached_input_tokens"] == 2
    assert usage["uncached_input_tokens"] == 11
    assert usage["coverage"]["cache"] == "complete"


@pytest.mark.parametrize("root,child", [("jiuwen", "smolagents"), ("smolagents", "jiuwen")])
def test_child_uses_the_root_run_summary(monkeypatch, root, child):
    collector = TurnMetrics("delegation-root")
    info, state, _, cores = asyncio.run(run_collaboration(
        monkeypatch, parent_core=root, child_core=child, protocol="text", turn_metrics=collector,
    ))
    assert info.attempt_outcome == "completed"
    assert ("delegate", child) in cores
    assert state["parent"] and state["child"]
    assert collector.finish()["usage"]["total_tokens"] == 15 * (len(state["parent"]) + len(state["child"]))


@pytest.mark.parametrize("first", ["jiuwen", "smolagents"])
def test_summary_call_usage_and_context_evidence(monkeypatch, first):
    collector = TurnMetrics("compaction-root")
    with context_database(monkeypatch) as engine:
        result = asyncio.run(run_context_scenario(
            monkeypatch, engine, original=first, protocol="text", cm=True, turn_metrics=collector,
        ))
    assert result["summaries"]
    summary = collector.finish()
    main_calls = [request for phase, request in result["calls"] if phase == "followup"]
    assert summary["usage"]["total_tokens"] == 36_010 * len(main_calls) + 30 * len(result["summaries"])
    assert summary["context"]["used_tokens"] > 0
    assert summary["context"]["auto_compaction_enabled"] is True
    assert summary["context"]["checkpoint_used_tokens"] < summary["context"]["checkpoint_before_tokens"]
