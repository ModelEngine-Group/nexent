# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from datetime import datetime
from time import monotonic

import pytest

from nexent.memory.dreaming import (
    DreamingMemoryUnit,
    DreamingSummarizationOutput,
    build_user_memory_summary,
    units_from_decisions,
)


def _unit(unit_id, content, *, new=False, evidence=None, constraint=False):
    return DreamingMemoryUnit(unit_id=unit_id, content=content, evidence_ids=evidence or [unit_id],
                              is_new=new, strong_constraint=constraint, source_updated_at=datetime(2026, 8, 13))


def test_ac060_retries_validation_then_accepts():
    calls = []
    def summarize(request):
        calls.append(request)
        if request.attempt == 1:
            return DreamingSummarizationOutput(markdown="bad")
        return DreamingSummarizationOutput(markdown="## Measured Value\n\n- value 7")
    result = build_user_memory_summary(parent_units=[], new_units=[_unit("n", "value 7", new=True)],
                                    max_chars=100, summarizer=summarize, backoff_base_seconds=0)
    assert len(calls) == 2
    assert "first_line_must_be_section_heading" in calls[1].validation_feedback
    assert result.summarization_attempts == 2


def test_ac061_invalid_markup_and_missing_literal_use_fallback():
    for output in (
        DreamingSummarizationOutput(markdown="## Contact Details\n\n```x```"),
        DreamingSummarizationOutput(markdown="## Contact Details\n\n- omitted"),
    ):
        result = build_user_memory_summary(parent_units=[], new_units=[_unit("n", "email a@example.com rule 7", new=True)],
                                        max_chars=120, summarizer=lambda _: output, max_attempts=1)
        assert result.summarization_status == "mechanical_fallback"
        assert result.summarization_audit[0]["outcome"] == "rejected"

def test_model_timeout_is_deferred_without_retries_or_fallback():
    attempts = []

    def summarize(request):
        attempts.append(request.attempt)
        raise TimeoutError

    with pytest.raises(TimeoutError):
        build_user_memory_summary(
            parent_units=[], new_units=[_unit("n", "value", new=True)], summarizer=summarize,
            deadline=monotonic() + 30,
        )
    assert attempts == [1]


@pytest.mark.parametrize("retry_succeeds", [False, True])
def test_model_timeout_without_deadline_retries_then_allows_fallback(retry_succeeds):
    def summarize(request):
        if retry_succeeds and request.attempt == 2:
            return DreamingSummarizationOutput(markdown="## Preferences\n\n- Prefers quiet rooms.")
        raise TimeoutError

    result = build_user_memory_summary(
        parent_units=[], new_units=[_unit("n", "Prefers quiet rooms.", new=True)],
        summarizer=summarize, backoff_base_seconds=0,
    )
    assert result.summarization_attempts == 2
    assert result.summarization_audit[0]["outcome"] == "model_error"
    assert result.summarization_status == ("summarized" if retry_succeeds else "mechanical_fallback")


def test_dreaming_receives_source_time_beside_verbatim_short_term_text():
    content = "The user will listen to ‘Tomorrow’ on a trip to the zoo tomorrow."
    unit = _unit("n", content, new=True)
    unit.source_turn_time = "2026-12-01T16:20:00+08:00"

    def summarize(request):
        assert request.units[0].content == content
        assert "Source turn time: 2026-12-01T16:20:00+08:00\n\n" + content in request.new_evidence_markdown
        return DreamingSummarizationOutput(
            markdown="## Zoo trip\n\n- The user plans to visit the zoo on 2026-12-02 and listen to ‘Tomorrow’."
        )

    result = build_user_memory_summary(parent_units=[], new_units=[unit], summarizer=summarize)
    assert result.summarization_status == "summarized"
    assert content in result.raw_content
    assert "‘Tomorrow’" in result.markdown


def test_ac062_no_new_evidence_skips_model_and_preserves_active_content():
    calls = []
    parent = _unit("old", "## Existing Preference\n\n- unchanged")
    result = build_user_memory_summary(parent_units=[parent], new_units=[], summarizer=lambda req: calls.append(req))
    assert calls == []
    assert result.summarization_status == "no_new_evidence"


def test_ac063_fallback_prioritizes_manual_constraint_and_records_omissions():
    result = build_user_memory_summary(
        parent_units=[_unit("manual", "must keep", constraint=True)],
        new_units=[_unit("new", "new information", new=True), _unit("extra", "extra information", new=True)],
        max_chars=65, summarizer=None,
    )
    assert result.summarization_status == "mechanical_fallback"
    assert "must keep" in result.markdown
    assert result.omitted_evidence_ids
    assert result.published_char_count <= 90


def test_ac069_requires_topical_unique_sections_with_bullets_and_no_h1():
    invalid_values = (
        "# User Memory\n\n## Projects\n\n- alpha",
        "## Facts\n\n- alpha",
        "## Projects\n\n- alpha\n\n## Projects\n\n- beta",
        "## Projects\n\nA paragraph without bullets",
        "## E0001\n\n- alpha",
        "## Map Summary 1\n\n- alpha",
    )
    for value in invalid_values:
        result = build_user_memory_summary(
            parent_units=[], new_units=[_unit("n", "alpha", new=True)], max_chars=200,
            summarizer=lambda _request, value=value: DreamingSummarizationOutput(markdown=value),
            max_attempts=1,
        )
        assert result.summarization_status == "mechanical_fallback"


def test_ac071_preserves_high_value_ids_and_manual_numbers_but_not_narrative_numbers():
    accepted = DreamingSummarizationOutput(
        markdown="## Account Access\n\n- Use ABC-42 at a@example.com\n- Manual limit is 7"
    )
    result = build_user_memory_summary(
        parent_units=[_unit("manual", "Manual limit is 7", constraint=True)],
        new_units=[_unit("story", "Chapter 12 used account ABC-42 and a@example.com", new=True)],
        max_chars=300, summarizer=lambda _request: accepted,
    )
    assert result.summarization_status == "summarized"
    assert "Chapter 12" not in result.markdown


@pytest.mark.parametrize(
    "tolerance, length, heading, feedback",
    [
        (5, 10500, "Communication Preferences", None),
        (5, 10501, "Communication Preferences", "content_over_limit:1"),
        (0, 10001, "Communication Preferences", "content_over_limit:1"),
        (5, 10500, "Summary", "generic_section_heading"),
    ],
)
def test_ac006_only_length_validation_uses_tolerance(tolerance, length, heading, feedback):
    prefix = f"## {heading}\n\n- "
    output = prefix + "字" * (length - len(prefix))
    requests = []

    def summarize(request):
        requests.append(request)
        return DreamingSummarizationOutput(markdown=output)

    result = build_user_memory_summary(
        parent_units=[], new_units=[_unit("new", "prefer short answers", new=True)],
        max_chars=10000, length_tolerance_percent=tolerance, max_attempts=2,
        summarizer=summarize, backoff_base_seconds=0,
    )

    assert requests[0].max_chars == 10000
    if feedback is None:
        assert len(requests) == 1
        assert result.summarization_status == "summarized"
        assert result.markdown == output
    else:
        assert len(requests) == 2
        assert feedback in requests[1].validation_feedback
        assert result.summarization_status == "mechanical_fallback"
        assert len(result.markdown) <= 10000


def test_summary_budget_prevents_retry_after_model_failure(monkeypatch):
    from nexent.memory.dreaming import version_builder

    calls = []

    def summarize(request):
        calls.append(request.attempt)
        monkeypatch.setattr(version_builder.time, "monotonic", lambda: 2.0)
        raise RuntimeError("Model unavailable")

    monkeypatch.setattr(version_builder.time, "monotonic", lambda: 0.0)
    unit = version_builder.DreamingMemoryUnit(unit_id="1", content="A durable fact", evidence_ids=["1"], is_new=True)
    with pytest.raises(TimeoutError, match="budget expired"):
        version_builder.build_user_memory_summary(
            parent_units=[], new_units=[unit], summarizer=summarize, deadline=1.0,
        )
    assert calls == [1]


def test_summary_retries_when_a_known_event_date_is_replaced():
    evidence = _unit("new", "The user camped on 2026-12-10.", new=True)
    requests = []

    def summarize(request):
        requests.append(request)
        date = "2027-01-10" if request.attempt == 1 else "2026-12-10"
        return DreamingSummarizationOutput(markdown=f"## Camping\n\n- The user camped on {date}.")

    # Keep the retry deterministic even when the product uses a nonzero backoff.
    result = build_user_memory_summary(parent_units=[], new_units=[evidence], summarizer=summarize,
                                       backoff_base_seconds=0)

    assert result.summarization_status == "summarized"
    assert result.summarization_attempts == 2
    assert requests[1].validation_feedback == [
        "missing_event_dates:2026-12-10", "unsupported_event_dates:2027-01-10",
    ]



def test_summary_cannot_reduce_the_precision_of_a_dated_chinese_fact():
    evidence = _unit("new", "用户于2026-12-10 07:30:42+08:00完成湖边写生。", new=True)
    result = build_user_memory_summary(
        parent_units=[], new_units=[evidence], max_attempts=1,
        summarizer=lambda _: DreamingSummarizationOutput(markdown="## 写生\n\n- 用户于2026-12-10完成湖边写生。"),
    )

    assert result.summarization_status == "mechanical_fallback"
    assert "missing_event_dates:2026-12-10T07:30:42+08:00" in result.summarization_audit[0]["validation"]


def test_negative_source_limit_rejected_before_processing():
    with pytest.raises(ValueError, match="source_limit must be non-negative"):
        units_from_decisions([], source_limit=-1)


@pytest.mark.parametrize("first_result", ["reject_then_expire_during_backoff", "invalid_after_deadline"])
def test_summary_does_not_start_inference_or_fallback_after_budget(monkeypatch, first_result):
    from types import SimpleNamespace

    from nexent.memory.dreaming import version_builder

    now = 0.0
    slept = []
    attempts = []

    def wait(seconds):
        nonlocal now
        slept.append(seconds)
        now += seconds + 2

    def summarize(request):
        nonlocal now
        attempts.append(request.attempt)
        if first_result == "invalid_after_deadline":
            now = 5
        return DreamingSummarizationOutput(markdown="invalid without a heading")

    monkeypatch.setattr(version_builder, "time", SimpleNamespace(monotonic=lambda: now, sleep=wait))
    with pytest.raises(TimeoutError, match="budget expired"):
        build_user_memory_summary(
            parent_units=[], new_units=[_unit("new", "prefers natural light", new=True)],
            max_attempts=1 if first_result == "invalid_after_deadline" else 2,
            deadline=2, summarizer=summarize, backoff_base_seconds=1,
        )

    assert attempts == [1]
    assert slept == ([] if first_result == "invalid_after_deadline" else [1])
