# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import threading
import time
from types import SimpleNamespace

import pytest

from nexent.memory.dreaming import (
    DreamingMemoryUnit,
    DreamingSummarizationRequest,
)
from nexent.core.concurrency import LanePolicy, ThreadManager
from management.services.memory.dreaming.summarizer import (
    TenantDreamingSummarizer,
    _load_prompt,
    _parse_summary_envelope,
)
from management.services.memory.dreaming import summarizer as memory_dreaming_summarizer


@pytest.mark.parametrize("value", ["", "# User Memory", "<summary>x", "x<summary>y</summary>",
                                    "<summary></summary>",
                                    "<summary>a</summary><summary>b</summary>",
                                    "<summary><summary>x</summary></summary>"])
def test_ac056_rejects_malformed_envelope(value):
    with pytest.raises(ValueError):
        _parse_summary_envelope(value)


def _request(units, max_chars=1000):
    return DreamingSummarizationRequest(
        prior_markdown="## Existing Preference\n\n- old", prior_source="manual",
        new_evidence_markdown="new", units=units, max_chars=max_chars, attempt=1,
    )


def _summarizer(model, limit=10000):
    value = TenantDreamingSummarizer.__new__(TenantDreamingSummarizer)
    value.tenant_id = "t"
    value.user_id = "u"
    value.model = model
    value.request_timeout = 1
    value.prompt = _load_prompt()
    value.max_summarization_input_chars = limit
    return value


def test_ac078_constructor_requires_and_applies_tenant_model(monkeypatch):
    monkeypatch.setattr(
        memory_dreaming_summarizer.tenant_config_manager,
        "get_model_config",
        lambda **_kwargs: None,
    )
    with pytest.raises(RuntimeError):
        TenantDreamingSummarizer("t", "u")

    config = {
        "model_name": "test-model", "base_url": "http://model", "api_key": "secret",
        "context_window_tokens": 1000, "max_input_tokens": 100, "model_factory": "openai", "ssl_verify": False,
        "display_name": "Test", "timeout_seconds": 3,
    }
    model = object()
    monkeypatch.setattr(
        memory_dreaming_summarizer.tenant_config_manager,
        "get_model_config",
        lambda **_kwargs: config,
    )
    monkeypatch.setattr(memory_dreaming_summarizer, "OpenAIModel", lambda **_kwargs: model)
    monkeypatch.setattr(memory_dreaming_summarizer, "get_model_name_from_config", lambda _config: "test-model")

    summarizer = TenantDreamingSummarizer("t", "u")
    assert summarizer.model is model
    assert summarizer.max_summarization_input_chars == 20_000


def test_ac078_small_chunk_set_is_returned_without_repartitioning():
    units = [DreamingMemoryUnit(unit_id="1", content="new", is_new=True)]
    chunks = TenantDreamingSummarizer._chunk_units(_request(units), 100)
    assert len(chunks) == 2
    assert chunks[0].startswith("## Current Active User Memory")


@pytest.fixture(autouse=True)
def monitoring_email(monkeypatch):
    monkeypatch.setattr(memory_dreaming_summarizer, "resolve_monitoring_user_email",
                        lambda user, tenant: "person@example.com", raising=False)


@pytest.fixture
def managed_model_lane(monkeypatch):
    import asyncio

    manager = ThreadManager(
        "dreaming-test", {"dreaming-model-io": LanePolicy("dreaming-model-io", 3, 3)}
    )
    manager.start()
    monkeypatch.setattr(memory_dreaming_summarizer, "config_thread_manager", manager)
    yield manager
    asyncio.run(manager.shutdown(timeout=1))


@pytest.mark.parametrize("limit", [100, 10000])
def test_model_timeout_discards_late_single_or_map_results(managed_model_lane, limit):
    calls = []
    release = threading.Event()

    def model(messages, *, timeout, _retry_empty_response):
        assert 0 < timeout <= 0.05 and not _retry_empty_response
        calls.append(messages[1]["content"])
        release.wait(1)
        return SimpleNamespace(content="<summary>## Late result</summary>")

    summarizer = _summarizer(model, limit=limit)
    summarizer.request_timeout = 0.05
    units = [DreamingMemoryUnit(unit_id="1", content="new " * 100, is_new=True)]
    try:
        with pytest.raises(TimeoutError):
            summarizer(_request(units))
        assert calls
        assert all("Task mode: reduce" not in prompt for prompt in calls)
    finally:
        release.set()


def test_ac057_under_limit_uses_exactly_one_model_call(managed_model_lane):
    class Model:
        def __init__(self): self.calls = []
        def __call__(self, messages, *, timeout, _retry_empty_response):
            from nexent.monitor import get_agent_monitoring_context, get_monitoring_context
            assert get_agent_monitoring_context().user_email == "person@example.com"
            assert get_monitoring_context()["user_id"] == "u"
            self.calls.append(messages)
            return SimpleNamespace(content="<summary>## Work Preferences\n\n- old\n- new</summary>")
    model = Model()
    result = _summarizer(model)(_request([DreamingMemoryUnit(unit_id="u1", content="new", is_new=True)]))
    assert result.metadata["mode"] == "single"
    assert len(model.calls) == 1
    assert "Source: manual" in model.calls[0][1]["content"]
    assert "Output exactly one <summary>" in model.calls[0][0]["content"]
    assert "Task mode: single" in model.calls[0][1]["content"]


def test_ac058_large_input_map_reduce_is_bounded_parallel_and_ordered(monkeypatch):
    lock = threading.Lock()
    active = maximum = 0
    reduce_prompt = ""
    task_modes = []
    task_times = []
    created_at = "2026-12-18T00:15:00Z"

    class Model:
        def __call__(self, messages, *, timeout, _retry_empty_response):
            nonlocal active, maximum, reduce_prompt
            prompt = messages[1]["content"]
            task_modes.append(next(line for line in prompt.splitlines() if line.startswith("Task mode:")))
            task_times.append(next(line for line in prompt.splitlines() if line.startswith("Task created at:")))
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.02)
            with lock: active -= 1
            if "Map Summary" in prompt:
                reduce_prompt = prompt
                return SimpleNamespace(content="<summary>## Combined Preferences\n\n- final</summary>")
            marker = "".join(code for text, code in (("alpha", "A"), ("beta", "B"), ("charlie", "C")) if text in prompt) or "P"
            return SimpleNamespace(content=f"<summary>## Topic {marker}\n\n- {marker}</summary>")

    manager = ThreadManager(
        service_name="dreaming-test",
        lane_policies={
            "dreaming-model-io": LanePolicy(
                name="dreaming-model-io", max_workers=3, max_queue_size=3
            )
        },
    )
    manager.start()
    monkeypatch.setattr(memory_dreaming_summarizer, "config_thread_manager", manager)
    units = [DreamingMemoryUnit(unit_id=str(i), content=text * 20, is_new=True)
             for i, text in enumerate(("alpha", "beta", "charlie"), 1)]
    try:
        result = _summarizer(Model(), limit=100)(_request(units).model_copy(update={"task_created_at": created_at}))
    finally:
        import asyncio

        asyncio.run(manager.shutdown(timeout=1))
    assert result.metadata["mode"] == "map_reduce"
    assert result.metadata["chunk_count"] == 3
    assert maximum <= 3
    assert task_modes.count("Task mode: map") == 3
    assert task_modes.count("Task mode: reduce") == 1
    assert task_times == [f"Task created at: {created_at}"] * 4
    assert reduce_prompt.index("## Map Summary 1") < reduce_prompt.index("## Map Summary 2") < reduce_prompt.index("## Map Summary 3")
    assert reduce_prompt.index("- A") < reduce_prompt.index("- B") < reduce_prompt.index("C", reduce_prompt.index("- B"))
    assert result.markdown.endswith("- final")


def test_ac013_dreaming_ignores_retired_input_capacity(monkeypatch):
    config = {"model_name": "controlled", "base_url": "http://model", "api_key": "synthetic",
              "context_window_tokens": 10000, "max_input_tokens": 1}
    monkeypatch.setattr(memory_dreaming_summarizer.tenant_config_manager, "get_model_config", lambda **kwargs: config)
    monkeypatch.setattr(memory_dreaming_summarizer, "OpenAIModel", lambda **kwargs: object())
    monkeypatch.setattr(memory_dreaming_summarizer, "get_model_name_from_config", lambda config: "controlled")
    first = TenantDreamingSummarizer("tenant", "user")
    config["max_input_tokens"] = 9000
    second = TenantDreamingSummarizer("tenant", "user")
    assert first.max_summarization_input_chars == second.max_summarization_input_chars == 30000
    config.pop("context_window_tokens")
    with pytest.raises(ValueError, match="combined model context window"):
        TenantDreamingSummarizer("tenant", "user")


@pytest.mark.parametrize("config_timeout", [-1, float("inf")])
def test_dreaming_rejects_unbounded_or_invalid_model_timeouts(monkeypatch, config_timeout):
    monkeypatch.setattr(memory_dreaming_summarizer.tenant_config_manager, "get_model_config", lambda **_: {
        "context_window_tokens": 10000, "timeout_seconds": config_timeout,
    })
    with pytest.raises(ValueError, match="positive and finite"):
        TenantDreamingSummarizer("t", "u")


@pytest.mark.parametrize("timed_out", [True, False])
def test_provider_error_uses_timeout_only_for_timeout_category(managed_model_lane, timed_out):
    from nexent.core.model_errors import ModelErrorCode, ModelInvocationTerminalError

    code = ModelErrorCode.TIMEOUT if timed_out else ModelErrorCode.CONNECTION_ERROR

    def model(_messages, **_kwargs):
        raise ModelInvocationTerminalError(code, 1)

    with pytest.raises(TimeoutError if timed_out else ModelInvocationTerminalError):
        _summarizer(model)(_request([]))


def test_legacy_memory_is_split_without_losing_content():
    unit = DreamingMemoryUnit(
        unit_id="legacy", content=("一条独立事实。 " * 400), is_new=True,
    )
    chunks = TenantDreamingSummarizer._chunk_units(_request([unit]), 2000, split_oversized=True)
    parts = [chunk.split("\n\n", 1)[1] for chunk in chunks]

    assert len(parts) > 1
    assert all(len(part) <= 1000 for part in parts)
    assert "".join(parts) == unit.content


@pytest.mark.parametrize("limit, expected_mode", [(20_000, "single"), (2_000, "map_reduce")])
def test_intermediate_summaries_use_the_model_input_budget(monkeypatch, limit, expected_mode):
    calls = []
    summarizer = _summarizer(None, limit=limit)

    def generate(sources, request, operation):
        calls.append((operation, sources, request.max_chars))
        return ["## Summary" for _ in sources]

    monkeypatch.setattr(summarizer, "_generate_stage", generate)
    units = [
        DreamingMemoryUnit(unit_id=f"draft:0:{index}", content=f"Draft {index}: " + "preference. " * 120,
                           is_new=True, is_intermediate_summary=True)
        for index in range(2)
    ]
    request = _request(units, max_chars=10_000).model_copy(update={
        "new_evidence_markdown": "\n\n".join(unit.content for unit in units),
    })

    assert summarizer(request).metadata["mode"] == expected_mode
    assert [operation for operation, _, _ in calls] == (
        ["dreaming_summarization"] if expected_mode == "single"
        else ["dreaming_summarization_map", "dreaming_summarization_reduce"]
    )
    assert all(sum(unit.content.strip() in source for source in calls[0][1]) == 1 for unit in units)
    assert all(max_chars == 10_000 for _, _, max_chars in calls)


def test_legacy_reduce_receives_the_full_prior_markdown(managed_model_lane):
    prior = "## Manual preferences\n\n- Do not change the previously agreed hours."
    inputs = []

    def model(messages, **_kwargs):
        prompt = messages[1]["content"]
        inputs.append(prompt)
        return SimpleNamespace(content="<summary>## Hours\n\n- Do not change the previously agreed hours.</summary>")

    unit = DreamingMemoryUnit(unit_id="legacy", content="User color notes. " * 120, is_new=True)
    request = _request([unit]).model_copy(update={"prior_markdown": prior})
    result = _summarizer(model)(request)

    assert result.metadata["mode"] == "map_reduce"
    assert len(inputs) > 2
    assert all(prior not in value for value in inputs[:-1])
    assert prior in inputs[-1] and "Task mode: reduce" in inputs[-1]


def test_legacy_map_waves_share_run_deadline_and_skip_reduce(monkeypatch):
    from concurrent.futures import Future

    now = 100.0
    deadlines = []

    def submit(lane, spec, target, source, request, operation, index, deadline):
        nonlocal now
        deadlines.append((operation, deadline))
        now += 1
        future = Future()
        future.set_result("## Topic\n\n- Evidence")
        return SimpleNamespace(future=future)

    monkeypatch.setattr(memory_dreaming_summarizer, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(memory_dreaming_summarizer, "config_thread_manager", SimpleNamespace(submit=submit))
    unit = DreamingMemoryUnit(unit_id="legacy", content="x" * 65536, is_new=True)
    request = _request([unit]).model_copy(update={"deadline": 105.0})
    summarizer = _summarizer(None)
    summarizer.request_timeout = 30
    with pytest.raises(TimeoutError):
        summarizer(request)

    assert deadlines == [("dreaming_summarization_map", 105.0)] * 6
