# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Review decisions for frozen LLM migrations and real-probe gating."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from management.services.model import migration_review as review
from test.backend.services.test_model_outlet_migration_service import build, row


def gateway(**changes):
    return build(row(model_name="deepseek-v4-flash", model_factory="OpenAI-API-Compatible", **changes))


def test_only_a_complete_unique_pair_passes_without_a_probe():
    profile = build(row(model_name="deepseek-v4-flash", model_factory="deepseek", base_url="https://api.deepseek.com/v1"))
    assert review.review_method(profile) == "catalog"
    assert review.review_method(gateway()) == "gateway_probe"
    assert review.review_method(build(row())) is None
    assert review.review_method(build(row(model_name="deepseek-v4-flash", model_factory="unknown-vendor"))) is None


@pytest.mark.parametrize("change", [
    {"defaulted_fields": ["capabilities.context.combined_window"]},
    {"unbound_legacy_parameters": ["unknown"]}, {"unmatched_atoms": ["model"]},
    {"reviewed_revision": 1}, {"origin": "other"}, {"version": "other"},
    {"unbound_legacy_parameters": None}, {"migrated_revision": 2},
])
def test_incomplete_or_previously_confirmed_migrations_are_not_eligible(change):
    profile = gateway()
    profile.provenance.provider_metadata["migration"].update(change)
    assert review.review_method(profile) is None


def test_ambiguous_provider_does_not_qualify_as_custom(monkeypatch):
    profile = gateway()
    monkeypatch.setattr(review, "migration_candidates", lambda *args: ([profile.model_profile_key], ["one", "two"]))
    assert review.review_method(profile) is None


@pytest.fixture
def worker(monkeypatch):
    async def inline(_name, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr(review, "run_blocking", inline)
    db = Mock()
    db.get_resolved_model_record.return_value = gateway()
    db.claim_migration_review.return_value = {"method": "gateway_probe"}
    monkeypatch.setattr(review, "outlets", db)
    probe = AsyncMock(return_value={"ok": True, "error": None, "config_revision": 1, "model_id": 42})
    monkeypatch.setattr(review, "validate_model_outlet", probe)
    return db, probe


@pytest.mark.asyncio
@pytest.mark.parametrize("ambiguous", [False, True], ids=["replaced-model", "multiple-matches"])
async def test_model_match_must_still_identify_only_the_saved_model(worker, monkeypatch, ambiguous):
    db, probe = worker
    saved = db.get_resolved_model_record.return_value
    candidates = [saved.model_profile_key, "other"] if ambiguous else ["other"]
    monkeypatch.setattr(review, "migration_candidates", lambda profile: (candidates, []))

    await review.review_migration(42, "tenant", 1)

    db.claim_migration_review.assert_not_called()
    probe.assert_not_awaited()
    db.finish_migration_review.assert_not_called()


@pytest.mark.asyncio
async def test_pending_list_failure_leaves_reviews_untouched(worker, caplog):
    db, probe = worker
    db.pending_migration_reviews.side_effect = RuntimeError("private database details")

    await review.review_pending_migrations()

    db.get_resolved_model_record.assert_not_called()
    db.claim_migration_review.assert_not_called()
    probe.assert_not_awaited()
    assert "Cannot list migrated models for review (RuntimeError)" in caplog.text
    assert "private database details" not in caplog.text


@pytest.mark.asyncio
async def test_gateway_probes_stored_revision_without_changing_status(worker):
    db, probe = worker
    await review.review_migration(42, "tenant", 1)
    request, tenant = probe.await_args.args
    assert tenant == "tenant" and request.outlet_id == 42 and request.expected_revision == 1
    assert request.patch is None and probe.await_args.kwargs == {"persist_status": False, "user_id": "system"}
    db.finish_migration_review.assert_called_once_with(42, "tenant", 1, db.claim_migration_review.return_value, passed=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [TimeoutError(), RuntimeError("private"), {"ok": False},
                                    {"ok": True, "model_id": 42, "config_revision": 2}])
async def test_probe_errors_and_stale_results_never_confirm(worker, failure, caplog):
    db, probe = worker
    if isinstance(failure, Exception):
        probe.side_effect = failure
    else:
        probe.return_value = failure
    await review.review_migration(42, "tenant", 1)
    assert db.finish_migration_review.call_args.kwargs == {"passed": False}
    assert "private" not in caplog.text


@pytest.mark.asyncio
async def test_lost_claim_does_not_probe_or_write(worker):
    db, probe = worker
    db.claim_migration_review.return_value = None
    await review.review_migration(42, "tenant", 1)
    probe.assert_not_awaited()
    db.finish_migration_review.assert_not_called()


@pytest.mark.asyncio
async def test_shutdown_cancels_without_confirming(worker):
    db, probe = worker
    probe.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await review.review_migration(42, "tenant", 1)
    db.finish_migration_review.assert_not_called()


@pytest.mark.asyncio
async def test_catalog_match_never_calls_provider_and_one_bad_record_does_not_stop_scan(worker):
    db, probe = worker
    exact = build(row(model_name="deepseek-v4-flash", model_factory="deepseek", base_url="https://api.deepseek.com"))
    db.pending_migration_reviews.return_value = [(41, "tenant", 1), (42, "tenant", 1)]
    db.get_resolved_model_record.side_effect = [ValueError("bad snapshot"), exact]
    await review.review_pending_migrations()
    probe.assert_not_awaited()
    db.claim_migration_review.assert_called_once_with(42, "tenant", 1, "catalog")
    assert db.finish_migration_review.call_args.kwargs == {"passed": True}


@pytest.mark.asyncio
async def test_runtime_start_order_retries_only_failed_connections(worker, monkeypatch):
    db, probe = worker
    unavailable = review.RuntimeServiceUnavailableError("starting")
    unavailable.__cause__ = review.httpx.ConnectError("not ready")
    probe.side_effect = [unavailable, probe.return_value]
    monkeypatch.setattr(review.asyncio, "sleep", AsyncMock())
    await review.review_migration(42, "tenant", 1)
    assert probe.await_count == 2
    assert db.finish_migration_review.call_args.kwargs == {"passed": True}


@pytest.mark.asyncio
async def test_runtime_read_timeout_does_not_repeat_a_dispatched_probe(worker, monkeypatch):
    db, probe = worker
    unavailable = review.RuntimeServiceUnavailableError("response unavailable")
    unavailable.__cause__ = review.httpx.ReadTimeout("response timed out")
    probe.side_effect = [unavailable, probe.return_value]
    sleep = AsyncMock()
    monkeypatch.setattr(review.asyncio, "sleep", sleep)

    await review.review_migration(42, "tenant", 1)

    probe.assert_awaited_once()
    sleep.assert_not_awaited()
    db.finish_migration_review.assert_called_once_with(
        42, "tenant", 1, db.claim_migration_review.return_value, passed=False
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [(42, "tenant", 2), (42, "other", 1), (43, "tenant", 1)])
async def test_wrong_identity_or_revision_is_skipped(worker, args):
    db, probe = worker
    await review.review_migration(*args)
    db.claim_migration_review.assert_not_called()
    probe.assert_not_awaited()
