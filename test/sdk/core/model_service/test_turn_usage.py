# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace

import pytest

from nexent.core.model_service.adapters.openai_chat import OpenAIChatAdapter, record_openai_usage
from nexent.core.model_service.http_contracts import RawHttpResponse
from nexent.core.model_service.turn_usage import (
    TurnMetrics,
    chat_usage,
    record_chat_usage,
    register_attempt,
    register_unreported_delegate,
    root_turn_metrics,
    turn_usage_scope,
    usage_attempt,
)


@pytest.mark.parametrize("payload", [
    {"prompt_tokens": 1000, "completion_tokens": 200, "prompt_tokens_details": {"cached_tokens": 800}},
    {"completion_tokens": 200, "prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200},
])
def test_normalize_chat_usage(payload):
    assert chat_usage(payload) == {
        "input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200,
        "cached_input_tokens": 800, "uncached_input_tokens": 200,
    }


def test_cache_conflict_preserves_total_and_explicit_zero_remains_known():
    raw = {"prompt_tokens": 100, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 0}}
    assert chat_usage(raw)["cached_input_tokens"] == 0
    raw["prompt_cache_hit_tokens"] = 5
    usage = chat_usage(raw)
    assert usage["cached_input_tokens"] is None
    assert usage["total_tokens"] == 110


@pytest.mark.parametrize(
    "capability,cache_fields,expected",
    [
        ("unknown", {"prompt_cache_hit_tokens": 1536, "prompt_cache_miss_tokens": 87}, 1536),
        ("unknown", {"prompt_tokens_details": {"cached_tokens": 0}}, 0),
        ("unknown", {"prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 1623}, 0),
        ("unknown", {"prompt_cache_hit_tokens": 1536, "prompt_cache_miss_tokens": 1}, None),
        ("unknown", {"prompt_tokens_details": {"cached_tokens": 2000}}, None),
        ("unknown", {}, None),
        ("unsupported", {"prompt_tokens_details": {"cached_tokens": 1536}}, None),
    ],
)
def test_openai_adapter_uses_response_fields_and_protocol_capability(capability, cache_fields, expected):
    profile = SimpleNamespace(capabilities=SimpleNamespace(usage=SimpleNamespace(input_includes_cached=capability)))
    raw = {"prompt_tokens": 1623, "completion_tokens": 1, "total_tokens": 1624, **cache_fields}
    summary = TurnMetrics("run")
    with turn_usage_scope(summary, "root"), usage_attempt("request", 1):
        record_openai_usage(raw, profile)
    usage = summary.finish()["usage"]
    assert usage["cached_input_tokens"] == expected
    assert usage["uncached_input_tokens"] == (None if expected is None else 1623 - expected)
    assert usage["coverage"]["cache"] == ("unknown" if expected is None else "complete")
    assert usage["total_tokens"] == 1624


def test_retries_and_child_usage_count_once_and_missing_attempt_marks_partial():
    summary = TurnMetrics("run")
    with turn_usage_scope(summary, "root"):
        for attempt, output in [(1, 100), (2, 200)]:
            with usage_attempt("request", attempt):
                register_attempt()
                raw = {"prompt_tokens": 1000, "completion_tokens": output}
                record_chat_usage(raw)
                record_chat_usage(raw)
        with turn_usage_scope(summary, "subagent"), usage_attempt("child", 1):
            register_attempt()
        summary.add_compaction(1000, 200)
    data = summary.finish()
    assert data["usage"]["total_tokens"] == 2300
    assert data["usage"]["output_tokens"] == 300
    assert data["usage"]["coverage"] == {
        "total": "partial", "input": "partial", "output": "partial", "cache": "unknown",
    }
    assert data["compaction"]["latest"] == {"before_tokens": 1000, "after_tokens": 200}


def test_total_only_and_missing_split_are_independent():
    summary = TurnMetrics("run")
    with turn_usage_scope(summary, "root"), usage_attempt("request", 1):
        register_attempt()
        record_chat_usage({"total_tokens": 200})
    data = summary.finish()["usage"]
    assert data["total_tokens"] == 200
    assert data["input_tokens"] is None
    assert data["coverage"]["total"] == "complete"
    assert data["coverage"]["input"] == "unknown"


@pytest.mark.parametrize("raw,expected", [
    (None, {}),
    ({"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 6},
     {"input_tokens": None, "output_tokens": None, "total_tokens": 6,
      "cached_input_tokens": None, "uncached_input_tokens": None}),
])
def test_invalid_usage_and_inconsistent_totals_preserve_only_known_values(raw, expected):
    assert chat_usage(raw) == expected


def test_unreported_delegate_and_partial_token_split_keep_totals_partial():
    metrics = TurnMetrics("root")
    with turn_usage_scope(metrics, "root"):
        assert root_turn_metrics() is metrics
        register_attempt()
        record_chat_usage({"total_tokens": 999})
        with usage_attempt("first", 1):
            register_attempt()
            record_chat_usage({"prompt_tokens": 7})
        with turn_usage_scope(metrics, "subagent"):
            assert root_turn_metrics() is None
            register_unreported_delegate("delegated")
    assert root_turn_metrics() is None
    usage = metrics.finish()["usage"]
    assert (usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]) == (7, None, 7)
    assert usage["coverage"] == {"input": "partial", "output": "unknown", "total": "partial", "cache": "unknown"}


def test_non_comparable_compaction_counts_but_does_not_replace_the_latest_pair():
    metrics = TurnMetrics("root")
    metrics.update_context(used_tokens=25)
    metrics.add_compaction(100, 25)
    metrics.add_compaction(25, 30)
    first = metrics.finish()
    assert first["compaction"] == {"applied_count": 2, "latest": {"before_tokens": 100, "after_tokens": 25}}
    metrics.start(("late", 1))
    metrics.record(("late", 1), {"total_tokens": 30})
    metrics.update_context(used_tokens=30)
    metrics.add_compaction(25, 10)
    assert metrics.finish() == first


@pytest.mark.parametrize("body,expected", [
    (b'{"usage":{"prompt_tokens":11,"completion_tokens":2}}', 13),
    (b"not JSON", None),
    (b"[]", None),
])
def test_http_error_counts_only_reported_usage(body, expected):
    profile = SimpleNamespace(capabilities=SimpleNamespace(usage=SimpleNamespace(input_includes_cached="unknown")))
    metrics = TurnMetrics("root")
    with turn_usage_scope(metrics, "root"), usage_attempt("request", 1):
        register_attempt()
        OpenAIChatAdapter().observe_error_usage(RawHttpResponse(429, {}, body), profile)
    usage = metrics.finish()["usage"]
    assert usage["total_tokens"] == expected
    assert usage["coverage"]["total"] == ("unknown" if expected is None else "complete")
