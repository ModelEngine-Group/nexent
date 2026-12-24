# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise durable Dreaming stages without a running provider or database."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime
from time import monotonic
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from management.services.memory.dreaming import drafts
from nexent.memory.dreaming import DreamingMemoryUnit, DreamingSummarizationOutput


@pytest.fixture
def draft_storage(monkeypatch):
    batches = {}
    sources = {
        1: "Likes outdoor walks.",
        2: "Prefers a quiet workspace.",
    }
    base = {"version_id": 2, "content": "## Interests\n\nSketches landscapes.", "source": "manual"}
    active = MagicMock(return_value=base)
    publish = MagicMock(return_value={"version_id": 3})
    finish = MagicMock()
    monkeypatch.setattr(drafts.long_term, "get_active", active)
    monkeypatch.setattr(drafts.long_term, "create_and_activate", publish)
    monkeypatch.setattr(drafts, "get_db_session", lambda: nullcontext(object()))
    monkeypatch.setattr(drafts.jobs, "try_scope_lock", lambda *_: nullcontext(True))
    monkeypatch.setattr(drafts.jobs, "bounded_lock_wait", lambda *_: nullcontext())
    monkeypatch.setattr(drafts.jobs, "lock_running_draft", lambda _: True)
    def save_batch(_, stage, position, content, ids):
        batches[stage, position] = {"position": position, "content": content, "evidence_ids": ids}
        return True

    monkeypatch.setattr(drafts.jobs, "save_draft_batch", save_batch)
    monkeypatch.setattr(drafts.jobs, "read_draft_batches", lambda _, s, i, n: [
        batches[(s, j)] for j in range(i, i+n) if (s, j) in batches
    ])
    monkeypatch.setattr(drafts.jobs, "update_audit", MagicMock())
    monkeypatch.setattr(drafts.jobs, "mark_draft_promoted", lambda _, ids: len(ids))
    monkeypatch.setattr(drafts.jobs, "clear_draft_batches", lambda _: batches.clear())
    monkeypatch.setattr(drafts.jobs, "requeue", lambda _: "queued")
    monkeypatch.setattr(drafts.jobs, "finish_audit", finish)
    monkeypatch.setattr(drafts.record, "list_memory_records", lambda _, **opts: [
        {"memory_id": key, "agent_id": "7", "content": sources[key]}
        for key in opts["memory_ids"] if key in sources
    ])
    monkeypatch.setattr(drafts.record, "dreaming_source_fingerprints", lambda _t, _u, _a, ids, **opts: [
        SimpleNamespace(memory_id=key, fingerprint=drafts.evidence_fingerprint(sources[key]), agent_id="7")
        for key in ids if key in sources
    ])

    def summarize(request):
        for unit in request.units:
            assert unit.is_intermediate_summary is unit.unit_id.startswith("draft:")
        items = [
            line.strip().removeprefix("- ")
            for unit in request.units
            for line in unit.content.splitlines()
            if line.strip() and not line.startswith("## ")
        ]
        return DreamingSummarizationOutput(
            markdown="## Interests\n\n" + "\n".join(f"- {item}" for item in items),
        )

    units = [DreamingMemoryUnit(unit_id=str(key), content=value, evidence_ids=[str(key)])
             for key, value in sources.items()]
    state = drafts.plan(base, [[unit] for unit in units], {
        "long_term_max_chars": 1000, "summarization_max_attempts": 1,
        "long_term_length_tolerance_percent": 0,
    }, datetime(2026, 12, 21))
    state["decision_count"] = 2

    def step(summarizer=summarize):
        result = drafts.advance(run_id=1, tenant_id="t", user_id="u", agent_id="7", state=state,
                                task_created_at="2026-12-18T00:15:00Z",
                                deadline=monotonic() + 30, summarize=summarizer,
                                authorize=lambda sources: None, oversized=lambda _: False)
        # Subsequent execution starts from the persisted snapshot.
        snapshot = deepcopy(state)
        state.clear()
        state.update(snapshot)
        return result

    return SimpleNamespace(step=step, publish=publish, finish=finish, state=state, sources=sources,
                           batches=batches, active=active)


@pytest.mark.parametrize("omit_one", [False, True])
def test_draft_maps_then_reduces_before_single_publish(draft_storage, omit_one):
    data = draft_storage
    assert data.step()["status"] == "queued"
    if omit_one:
        assert drafts.defer_map_batch(1, data.state)["status"] == "queued"
    else:
        assert data.step()["status"] == "queued"
    assert len(data.batches) == 2
    assert data.step()["status"] == "queued"
    data.publish.assert_not_called()
    assert data.step()["version"] == {"version_id": 3}
    assert data.publish.call_args.kwargs["evidence_ids"] == (["1"] if omit_one else ["1", "2"])
    assert data.publish.call_args.kwargs["fallback_details"]["used"] is False
    assert "Sketches landscapes" in data.publish.call_args.kwargs["content"]
    assert data.finish.call_args.kwargs["deferred_count"] == int(omit_one)
    assert not data.batches


@pytest.mark.parametrize("has_parent", [False, True])
def test_draft_publication_reports_fallback_from_a_persisted_batch(draft_storage, has_parent):
    data = draft_storage
    if not has_parent:
        data.active.return_value = None
        data.state["parent_id"] = None
    data.state["batches"] = data.state["batches"][:1]
    data.state["decision_count"] = 1

    # An invalid summary allows the ordinary Map input to use mechanical fallback.
    assert data.step(lambda _: DreamingSummarizationOutput(markdown="invalid"))["status"] == "queued"
    assert drafts.jobs.update_audit.call_args.args[1]["draft"]["fallback_used"] is True
    assert data.step()["status"] == "completed"
    publication = data.publish.call_args.kwargs
    assert publication["fallback_details"]["used"] is True
    assert publication["generation_audit"]["status"] == ("summarized" if has_parent else "mechanical_fallback")
    assert publication["evidence_ids"] == ["1"]


def test_empty_draft_carries_missing_evidence_without_publishing(draft_storage):
    data = draft_storage
    drafts.defer_map_batch(1, data.state)
    drafts.defer_map_batch(1, data.state)
    assert data.step()["status"] == "queued"
    assert data.step()["reason"] == "processing_deferred"
    data.publish.assert_not_called()
    assert data.finish.call_args.kwargs["deferred_count"] == 2


@pytest.mark.parametrize("change", ["parent", "before_map", "before_publish"])
def test_draft_stops_when_published_parent_or_source_changes(draft_storage, change):
    data = draft_storage
    if change == "parent":
        data.active.return_value = {"version_id": 5}
    elif change == "before_map":
        data.sources.pop(1)
    else:
        for _ in range(3):
            assert data.step()["status"] == "queued"
        data.sources.pop(1)
    with pytest.raises(drafts.DraftInvalidated):
        data.step()
    data.publish.assert_not_called()
    data.finish.assert_not_called()



def test_draft_does_not_advance_checkpoint_when_publication_cas_loses(draft_storage):
    data = draft_storage
    for _ in range(3):
        assert data.step()["status"] == "queued"
    data.publish.return_value = None

    with pytest.raises(drafts.DraftInvalidated, match="published memory changed"):
        data.step()

    assert data.publish.call_args.kwargs["expected_active_version_id"] == 2
    data.finish.assert_not_called()
    assert set(data.batches) == {(0, 0), (0, 1), (1, 0)}
