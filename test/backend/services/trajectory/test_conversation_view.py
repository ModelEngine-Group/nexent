# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Conversation projection keeps latest state independent of matching history."""

from uuid import uuid4

import pytest
import test_collection as collection_fixtures
from contracts.system.trajectory import RecordsQuery
from ops.services.trajectory.access import Actor
from ops.services.trajectory.collection import records
from ops.services.trajectory.primitives import QueryError

service = collection_fixtures.service

ACTOR = Actor("admin", "t", "OPS")


@pytest.mark.parametrize("view", ["execution", "conversation"])
def test_multiselect_uses_any_model_and_any_status_without_double_counting(service, view):
    meta = service.archive.manifest.return_value
    meta["runs"][0]["business_status"] = "failed"
    selected = {"status": ["success", "cancelled"], "model": ["model", "missing"]}
    result = records(service, ACTOR, selected, view=view)
    assert result["total"] == (1 if view == "conversation" else 2)
    assert result["summary"]["ttft"]["sample_count"] == (3 if view == "conversation" else 2)
    if view == "conversation":
        assert result["items"][0]["matching_execution_count"] == 3
        assert result["items"][0]["duration_ms"] == 30
        assert records(service, ACTOR, {"status": ["error", "cancelled"]}, view=view)["total"] == 0
    assert records(service, ACTOR, {"model": ["mod", "other"]}, view=view)["total"] == 0


@pytest.mark.parametrize("view", ["conversation", "execution"])
def test_conversation_search_never_matches_child_span_ids(service, view):
    row = service.catalog.resolve.return_value
    row["conversation_title"] = "月报 Budget_10%"
    expected = 1 if view == "conversation" else 3
    for text in ("月报", "BUDget", "_10%", "1"):
        assert records(service, ACTOR, {"conversation_query": text}, view=view)["total"] == expected
    baseline = records(service, ACTOR, {}, view=view)["summary"]
    for text in ("child-0", "missing", "x10%"):
        result = records(service, ACTOR, {"conversation_query": text}, view=view)
        assert result["total"] == 0
        assert result["summary"] == baseline
    row["conversation_title"] = None
    assert records(service, ACTOR, {"conversation_query": "1"}, view=view)["total"] == expected


def test_latest_cancelled_round_is_not_grouped_with_failed_rounds(service):
    meta = service.archive.manifest.return_value
    meta["runs"][-1]["business_status"] = "cancelled"
    response = records(service, ACTOR, {"status": "cancelled"}, view="conversation")
    assert response["total"] == 1 and response["items"][0]["status"] == "cancelled"
    assert response["items"][0]["duration_ms"] == 30
    assert response["items"][0]["usage"]["total"] == 15
    assert records(service, ACTOR, {"status": "error"}, view="conversation")["total"] == 0


def test_conversation_view_aggregates_all_rounds_but_summarizes_matches(service):
    meta = service.archive.manifest.return_value
    meta["runs"][0]["business_status"] = "failed"
    response = records(service, ACTOR, {"id_query": "child-0"}, view="conversation")
    assert response["total"] == 1
    row = response["items"][0]
    assert row["status"] == "success"
    assert row["trajectory_id"] == meta["runs"][-1]["trajectory_id"]
    assert row["round_count"] == row["execution_count"] == 3
    assert row["matching_execution_count"] == 1
    assert row["duration_ms"] == 30 and row["usage"]["total"] == 15
    assert response["summary"]["duration"]["mean_ms"] == 0
    assert response["summary"]["conversation_duration"]["p50_ms"] == 0
    assert (
        records(service, ACTOR, {"status": "error"}, view="conversation")["total"] == 0
    )
    assert (
        records(
            service,
            ACTOR,
            {"status": "success", "id_query": "child-0"},
            view="conversation",
        )["total"]
        == 1
    )
    assert records(service, ACTOR, {})["total"] == 3


@pytest.mark.parametrize("state", ["expired", "not_captured", "unarchived", "corrupt"])
def test_latest_availability_cannot_be_replaced_by_historical_success(service, state):
    meta = service.archive.manifest.return_value
    latest = meta["runs"][-1]
    if state == "not_captured":
        meta.update(latest_source_captured=False, source_coverage_verified=True)
    elif state == "expired":
        latest.update(capture_state="expired", cleanup_reason="manual")
    elif state == "unarchived":
        latest.update(publication_no=None, capture_state="writing")
    else:
        latest["capture_state"] = "corrupt"
    result = records(service, ACTOR, {}, view="conversation")
    row = result["items"][0]
    assert row["availability"] == state and row["status"] is None
    assert row["coverage"]["complete"] is False
    assert (
        records(service, ACTOR, {"status": "success"}, view="conversation")["total"]
        == 0
    )
    if state in {"expired", "not_captured"}:
        assert (
            records(service, ACTOR, {"status": state}, view="conversation")["total"]
            == 1
        )
    if state == "expired":
        assert row["cleanup_reason"] == "manual"
    assert row["duration_ms"] is not None


def test_uncaptured_conversation_counts_without_invented_metrics(service):
    service.archive.manifest.return_value = None
    result = records(service, ACTOR, {"status": "not_captured"}, view="conversation")
    assert result["total"] == result["summary"]["conversation_count"] == 1
    row = result["items"][0]
    assert row["trajectory_id"] is None and row["round_count"] == 0
    assert row["duration_ms"] is None and row["usage"] is None
    assert result["summary"]["duration"]["sample_count"] == 0
    assert result["summary"]["conversation_duration"]["p50_ms"] is None
    service.load.assert_not_called()


def test_fresh_conversation_list_uses_latest_execution_after_publication(service):
    first = records(service, ACTOR, {}, view="conversation")
    meta = service.archive.manifest.return_value
    last = meta["runs"][-1]
    meta["runs"].append(
        {
            **last,
            "trajectory_id": str(uuid4()),
            "turn_no": 4,
            "publication_no": 4,
            "business_status": "failed",
        }
    )
    meta["publication_no"] = 4
    fresh = records(service, ACTOR, {}, view="conversation")
    assert first["items"][0]["status"] == "success" and first["items"][0]["round_count"] == 3
    assert fresh["items"][0]["status"] == "error" and fresh["items"][0]["round_count"] == 4
    assert "query_id" not in first and "query_id" not in fresh


def test_detail_uses_its_own_publication_boundary_and_cursor(service):
    summary = records(service, ACTOR, {"id_query": "child-1"}, view="conversation")
    assert summary["items"][0]["matching_execution_count"] == 1
    meta = service.archive.manifest.return_value
    last = meta["runs"][-1]
    meta["runs"].append(
        {**last, "trajectory_id": str(uuid4()), "turn_no": 4, "publication_no": 4}
    )
    meta["publication_no"] = 4
    first_page = service.conversation(ACTOR, "1", limit=1)
    assert first_page["executions"][0]["round_no"] == 1
    assert first_page["executions"][0]["matches_filters"] is True
    meta["runs"].append(
        {**last, "trajectory_id": str(uuid4()), "turn_no": 5, "publication_no": 5}
    )
    meta["publication_no"] = 5
    second = service.conversation(
        ACTOR, "1", cursor=first_page["next_cursor"], limit=10
    )
    assert [item["round_no"] for item in second["executions"]] == [2, 3, 4]
    assert all(item["matches_filters"] is True for item in second["executions"])
    assert second["next_cursor"] is None
    latest = service.conversation(ACTOR, "1")
    assert [item["round_no"] for item in latest["executions"]] == [1, 2, 3, 4, 5]
    meta["cleanup_version"] += 1
    with pytest.raises(QueryError, match="snapshot_reset"):
        service.conversation(ACTOR, "1", cursor=first_page["next_cursor"])


def test_query_contract_restricts_four_states_to_conversation_view():
    assert RecordsQuery(view="conversation", status="expired").status == "expired"
    with pytest.raises(ValueError):
        RecordsQuery(status="expired")


def test_pruned_latest_summary_keeps_status_count_and_filter_proof(service):
    meta = service.archive.manifest.return_value
    latest = dict(meta["runs"][-1], capture_state="expired", cleanup_reason="manual")
    meta.update(latest_execution=latest, next_turn_no=4, had_expired_history=True)
    meta["runs"][:] = meta["runs"][:1]
    response = records(service, ACTOR, {"status": "expired"}, view="conversation")
    row = response["items"][0]
    assert row["round_count"] == 3 and row["trajectory_id"] is None
    assert row["availability"] == "expired" and row["cleanup_reason"] == "manual"
    assert row["status"] is None
    assert (
        records(service, ACTOR, {"status": "success"}, view="conversation")["total"]
        == 0
    )


def test_legacy_manifest_with_missing_latest_execution_stays_unknown(service):
    meta = service.archive.manifest.return_value
    meta.update(next_turn_no=5, had_expired_history=True)
    response = records(service, ACTOR, {}, view="conversation")
    assert response["items"][0]["availability"] == "unknown"
    assert response["items"][0]["status"] is None
    assert response["items"][0]["trajectory_id"] is None


def test_latest_run_past_retention_remains_readable_until_cleanup(service):
    from datetime import timedelta

    meta = service.archive.manifest.return_value
    meta["runs"][-1]["expires_at"] = (
        service.archive.store.clock() - timedelta(seconds=1)
    ).isoformat()
    assert records(service, ACTOR, {"status": "expired"}, view="conversation")["total"] == 0
    response = records(service, ACTOR, {"status": "success"}, view="conversation")
    assert response["total"] == 1
    assert response["items"][0]["availability"] == "available"
    assert response["items"][0]["cleanup_reason"] is None
