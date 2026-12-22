# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise Dreaming checkpoints and carryover on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from shared.postgres import apply_product_postgres_env

apply_product_postgres_env()

from infrastructure.rdb.client import bound_ambient_session, db_client
from infrastructure.rdb import memory_prompt, memory_store
from infrastructure.rdb.memory_prompt import read_prompt_memory_hits, record_prompt_memory_hits
from management.db.memory import record as memory_db
from management.db.memory import retrieval_hit as recall_db
from management.db.memory import dreaming as audit_db
from management.db.memory import long_term as version_db
from management.db.models import (
    AgentInfo, ConversationRecord, MemoryDreamingAudit, MemoryDreamingDecision,
    MemoryDreamingSchedule, MemoryLongTermVersion, MemoryRecord, MemoryRetrievalHit, MemoryUserConfig,
)
from management.services.memory.dreaming import service as dreaming
from management.services.memory.dreaming.scheduler import DreamingLeaseStore
from management.services.memory.long_term import LongTermMemoryConflict, LongTermMemoryService
from nexent.memory.dreaming import DreamingSummarizationOutput
from nexent.memory.models import MemoryLayer, MemorySearchRequest, MemorySearchResult


@pytest.fixture
def storage(monkeypatch):
    schema = "dreaming_window_" + uuid4().hex
    base = db_client.engine
    engine = base.execution_options(schema_translate_map={"nexent": schema})
    factory = sessionmaker(bind=engine)

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def use_disposable_schema(_conn, _cursor, statement, params, _context, _many):
        return statement.replace("nexent.", f"{schema}."), params

    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
            for model in (
                AgentInfo, ConversationRecord, MemoryRecord, MemoryRetrievalHit, MemoryUserConfig,
                MemoryDreamingAudit, MemoryDreamingDecision, MemoryDreamingSchedule, MemoryLongTermVersion,
            ):
                model.__table__.create(connection)
            connection.exec_driver_sql("""
                ALTER TABLE nexent.memory_records_t DROP COLUMN source_turn_time, DROP COLUMN source_turn_local_time
            """)
            migration = Path(__file__).resolve().parents[3] / "deploy/sql/migrations/v2.9.2_004_memory_checkpoint_and_drafts.sql"
            connection.exec_driver_sql(migration.read_text())
        monkeypatch.setattr(db_client, "session_maker", factory)
        yield factory
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        with base.connect() as connection:
            assert connection.scalar(text("SELECT to_regnamespace(:schema)"), {"schema": schema}) is None


def _tick(runner, run_id):
    job = audit_db.claim_queued("worker", 120)
    assert job is not None and job["run_id"] == run_id
    try:
        return runner.run(
            tenant_id=job["tenant_id"], user_id=job["user_id"], agent_id=job["agent_id"],
            run_id=run_id, min_score=0, min_recall_count=0, min_unique_queries=0,
        )
    finally:
        assert audit_db.release_lease(run_id, "worker")


def _summarize(request):
    blocks = [request.prior_markdown or "## Preferences"]
    blocks.extend(
        unit.content.removeprefix("## Preferences").strip() for unit in request.units if unit.is_new
    )
    return DreamingSummarizationOutput(markdown="\n\n".join(blocks))


@pytest.fixture
def enabled_dreaming(monkeypatch):
    monkeypatch.setattr(dreaming, "dreaming_allowed", lambda *_: True)
    monkeypatch.setattr(dreaming, "source_agent_allows_memory", lambda *_: True)
    monkeypatch.setattr(dreaming, "get_user_configs", lambda *_: {"MEMORY_SWITCH": "Y"})


@pytest.mark.case_id("MEM-DREAMING-D3-001")
@pytest.mark.stage("D3")
def test_dreaming_carries_unprocessed_evidence(storage, monkeypatch, enabled_dreaming):
    monkeypatch.setattr(dreaming, "DREAMING_BATCH_EVIDENCE_TOKENS", 45)
    now = datetime(2026, 12, 17, 10)
    monkeypatch.setattr(dreaming, "_utcnow", lambda: now)
    actual_cutoff = audit_db.read_evidence_cutoff
    monkeypatch.setattr(audit_db, "read_evidence_cutoff", lambda *_, **__: now)
    tenant, user, agent = "tenant", "owner", "7"

    def seed(created, content="I prefer working near a window.", owner=user):
        with storage.begin() as session:
            row = MemoryRecord(
                tenant_id=tenant, user_id=owner, agent_id=agent, layer="agent", memory_type="short_term",
                status="active", content=content, create_time=created,
                idempotency_key=uuid4().hex,
            )
            session.add(row)
            session.flush()
            return row.memory_id

    runner = dreaming.MemoryDreamingService(summarizer=_summarize)

    def run():
        run_id = audit_db.create_audit(tenant, user, agent, status="queued")
        for _ in range(50):
            result = _tick(runner, run_id)
            if result["status"] == "completed":
                return result
        pytest.fail("Dreaming did not complete its queued batches")

    recent = {seed(now - timedelta(days=1), f"I prefer workspace option {i}.") for i in range(14)}
    old = seed(now - timedelta(days=8))
    recalled = seed(now - timedelta(days=20))
    first = run()
    assert set(map(int, first["version"]["evidence_ids"])) == recent
    first_boundary = now
    assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (first_boundary, set())

    now += timedelta(days=1)
    with monkeypatch.context() as failing:
        def unavailable(*args, **kwargs):
            raise RuntimeError("Controlled database disconnect")
        failing.setattr(dreaming.memory_retrieval_hit_db, "aggregate_dreaming_stats", unavailable)
        with pytest.raises(dreaming.DreamingRunError):
            run()
    assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (first_boundary, set())

    fresh = seed(first_boundary)
    with storage.begin() as session:
        session.add(MemoryRetrievalHit(
            tenant_id=tenant, user_id=user, agent_id=agent, memory_id=recalled,
            occurred_at=first_boundary, create_time=first_boundary, query_hash="new", retrieval_score=1.0,
        ))
    monkeypatch.setattr(dreaming, "DREAMING_BATCH_EVIDENCE_TOKENS", 250)
    final = run()
    accepted = {int(value) for value in final["version"]["evidence_ids"]}
    assert accepted == recent | {fresh, recalled}
    assert old not in accepted
    assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (now, set())
    _assert_concurrent_inserts_respect_cutoff(storage, monkeypatch, actual_cutoff)


def _assert_concurrent_inserts_respect_cutoff(storage, monkeypatch, cutoff):
    tenant, user, agent = f"timeline-{uuid4().hex}", "owner", "7"
    monkeypatch.setattr(memory_store, "_require_scope", lambda *_: None)
    request = MemorySearchRequest(query="natural light", tenant_id=tenant, user_id=user, agent_id=agent)
    original_turn = "2026-12-18T00:15:00+08:00"
    with storage.begin() as session:
        old_rows = [
            MemoryRecord(tenant_id=tenant, user_id=user, agent_id=agent, layer="agent", memory_type="short_term",
                         content="Existing preference", create_time=datetime(2020, 1, 1), idempotency_key=uuid4().hex)
            for _ in range(2)
        ]
        session.add_all(old_rows)
        session.flush()
        old_before, old_after = [row.memory_id for row in old_rows]

    def write(recalled_id):
        memory_id, event = memory_store.write_agent_memory(
            tenant, user, int(agent), None, uuid4().hex, "Prefers natural light", "fixture-index",
            source_turn_time=datetime.fromisoformat(original_turn),
        )
        assert event == "ADD"
        record_prompt_memory_hits(request, [
            MemorySearchResult(memory_id=recalled_id, content="Existing preference", score=1.0, layer=MemoryLayer.AGENT),
        ])
        return memory_id

    observing = Event()
    lock = audit_db.lock_memory_timeline

    def observe_lock(*args, **kwargs):
        observing.set()
        return lock(*args, **kwargs)

    monkeypatch.setattr(audit_db, "lock_memory_timeline", observe_lock)
    lower = cutoff(tenant, user)
    # The test runner and Nexent-Test VM may have different wall clocks.
    monkeypatch.setattr(memory_prompt, "datetime", SimpleNamespace(now=lambda _: lower.replace(tzinfo=timezone.utc)))
    observing.clear()
    with ThreadPoolExecutor(max_workers=2) as pool:
        with storage.begin() as writer, bound_ambient_session(writer):
            before_id = write(old_before)
            future = pool.submit(cutoff, tenant, user)
            assert observing.wait(timeout=5)
            # A different user can still take a cutoff while the first writer is open.
            pool.submit(cutoff, tenant, "other").result(timeout=5)
            with pytest.raises(TimeoutError):
                future.result(timeout=0.15)
        through = future.result(timeout=5)

    after_id = memory_db.insert_memory_record({
        "tenant_id": tenant, "user_id": user, "agent_id": agent, "layer": "agent",
        "memory_type": "short_term", "idempotency_key": uuid4().hex, "content": "Prefers window seats",
    })
    assert after_id is not None
    assert recall_db.insert_retrieval_hits([{
        "tenant_id": tenant, "user_id": user, "agent_id": agent, "memory_id": old_after,
        "query_hash": "delayed", "occurred_at": lower, "retrieval_score": 0.9,
    }]) == 1
    upper = cutoff(tenant, user)

    def eligible(start, end):
        return {row["memory_id"] for row in memory_db.list_memory_records(
            tenant, user_id=user, agent_id=agent, layer="agent", memory_type="short_term",
            status="active", evidence_window=(start, end),
        )}

    assert eligible(lower, through) == {before_id, old_before}
    assert eligible(through, upper) == {after_id, old_after}
    assert read_prompt_memory_hits(request, [before_id, after_id])[before_id]["source_turn_time"] == original_turn
    records = memory_db.list_memory_records(tenant, user_id=user, memory_ids=[before_id, after_id])
    assert {row["memory_id"]: row["source_turn_time"] for row in records} == {
        before_id: original_turn, after_id: None,
    }
    assert {row["memory_id"] for row in recall_db.aggregate_dreaming_stats(
        tenant, user, agent, since=lower, through=through,
    )} == {old_before}
    assert {row["memory_id"] for row in recall_db.aggregate_dreaming_stats(
        tenant, user, agent, since=lower, through=upper,
    )} == {old_before, old_after}


@pytest.mark.case_id("MEM-DREAMING-D3-001")
@pytest.mark.stage("D3")
def test_scheduler_requeues_and_publishes_one_version(storage, monkeypatch, enabled_dreaming):
    tenant, user, agent = "tenant", "owner", "7"
    monkeypatch.setattr(dreaming, "DREAMING_BATCH_EVIDENCE_TOKENS", 40)

    def seed(content):
        return memory_db.insert_memory_record({
            "tenant_id": tenant, "user_id": user, "agent_id": agent, "layer": "agent",
            "memory_type": "short_term", "content": content, "idempotency_key": uuid4().hex,
        })

    ids = {seed("Enjoys afternoon walks."), seed("Prefers a desk facing a window.")}
    legacy = "用户喜欢记录每周散步路线。" * 450
    legacy_id = seed(legacy)
    assert None not in ids and legacy_id

    def summarize(request):
        if any(unit.content == legacy for unit in request.units):
            raise TimeoutError("Controlled timeout")
        return _summarize(request)

    runner = dreaming.MemoryDreamingService(summarizer=summarize)
    manual = LongTermMemoryService()
    parent = manual.create_manual(tenant, user, "user", "## Preferences\n\nReads in the evening.", None)
    first_draft = manual.save_draft(tenant, user, "user", "## Preferences\n\nReads outdoors.", None, parent["version_id"])
    manual_draft = manual.save_draft(
        tenant, user, "user", "## Preferences\n\nReads in the garden.", first_draft["revision"], parent["version_id"],
    )
    run_id = audit_db.create_audit(tenant, user, agent, status="queued")
    other_id = audit_db.create_audit(tenant, "other", agent, status="queued")

    with storage.begin() as writer:
        audit_db.lock_memory_timeline(writer, tenant, user, shared=True)
        started = monotonic()
        assert _tick(runner, run_id)["reason"] == "timeline_busy"
        assert monotonic() - started < 1
        assert _tick(runner, other_id)["status"] == "completed"
    assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (None, set())

    def make_due():
        with storage.begin() as session:
            session.execute(text("UPDATE nexent.memory_dreaming_audit_t SET available_at = now() WHERE run_id = :run_id"),
                            {"run_id": run_id})

    make_due()
    assert _tick(runner, run_id)["status"] == "queued"  # Persist the map plan.
    assert _tick(runner, run_id)["status"] == "queued"  # Persist the first batch.
    assert audit_db.read_run_state(run_id)[1]["position"] == 1
    assert audit_db.claim_queued("lost-worker", 120)["run_id"] == run_id
    assert audit_db.release_lease(run_id, "lost-worker")
    recovered = DreamingLeaseStore._materialize_and_claim("replacement-worker", 1, 120)
    assert recovered["run_id"] == run_id
    assert audit_db.read_run_state(run_id)[1]["position"] == 1
    with storage.begin() as session:
        session.execute(text(
            "UPDATE nexent.memory_dreaming_audit_t SET lock_until = now() - interval '1 second' WHERE run_id = :id"
        ), {"id": run_id})
    assert audit_db.recover_stale() == 1
    for _ in range(12):
        assert version_db.get_active(tenant, "user", user)["version_id"] == parent["version_id"]
        assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (None, set())
        make_due()
        result = _tick(runner, run_id)
        if result["status"] == "completed":
            break
    assert result["status"] == "completed"
    assert set(map(int, result["version"]["evidence_ids"])) == ids
    assert len(version_db.list_versions(tenant, "user", user)) == 2
    cutoff, deferred = audit_db.read_evidence_checkpoint(tenant, user, agent)
    assert cutoff is not None and deferred == {legacy_id}
    assert audit_db.read_run_state(run_id) == ("completed", None)
    assert manual.get_draft(tenant, user, "user") == manual_draft
    assert manual.get_draft(tenant, "other", "user") is None
    with pytest.raises(LongTermMemoryConflict):
        manual.save_draft(tenant, user, "user", "stale edit", None, parent["version_id"])
    with pytest.raises(LongTermMemoryConflict):
        manual.publish_draft(tenant, user, "user", manual_draft["revision"], parent["version_id"])
    audit_db.delete_user_dreaming_history(tenant, user)
    published = manual.publish_draft(tenant, user, "user", manual_draft["revision"], parent["version_id"])
    assert published["version_no"] > result["version"]["version_no"]
    assert published["content"] == manual_draft["content"]
    assert manual.get_draft(tenant, user, "user") is None
    with storage() as session:
        assert session.get(MemoryRecord, legacy_id).content == legacy


@pytest.mark.case_id("MEM-DREAMING-D3-001")
@pytest.mark.stage("D3")
def test_deleted_dreaming_run_cannot_publish(storage, enabled_dreaming):
    tenant, user, agent = "tenant", "owner", "7"
    parent = LongTermMemoryService().create_manual(tenant, user, "user", "## Preferences\n\nReads outdoors.", None)
    memory_db.insert_memory_record({
        "tenant_id": tenant, "user_id": user, "agent_id": agent, "layer": "agent",
        "memory_type": "short_term", "content": "Prefers afternoon walks.", "idempotency_key": uuid4().hex,
    })
    run_id = audit_db.create_audit(tenant, user, agent, status="queued")

    def summarize(request):
        if request.prior_markdown:
            audit_db.delete_user_dreaming_history(tenant, user)
        return _summarize(request)

    runner = dreaming.MemoryDreamingService(summarizer=summarize)
    assert _tick(runner, run_id)["status"] == "queued"
    assert _tick(runner, run_id)["status"] == "queued"
    assert audit_db.claim_queued("worker", 120)["run_id"] == run_id
    result = runner.run(tenant_id=tenant, user_id=user, agent_id=agent, run_id=run_id)
    assert result["reason"] == "draft_invalidated"
    assert audit_db.list_audits(tenant, user) == []
    assert audit_db.read_draft_batches(run_id, 0, 0, 1) == []
    assert not audit_db.save_draft_batch(run_id, 0, 0, "late summary", [])
    assert [row["version_id"] for row in version_db.list_versions(tenant, "user", user)] == [parent["version_id"]]


@pytest.mark.case_id("MEM-DREAMING-D3-001")
@pytest.mark.stage("D3")
def test_history_deletion_cleans_a_batch_committed_while_waiting(storage):
    tenant, user = "tenant", "owner"
    run_id = audit_db.create_audit(tenant, user, "7", status="running")
    assert audit_db.update_audit(run_id, {"draft": {"stage": 0}})
    deleting = Event()
    engine = storage.kw["bind"]

    @event.listens_for(engine, "before_cursor_execute")
    def observe_delete(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("DELETE FROM") and ".memory_dreaming_audit_t" in statement:
            deleting.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with storage.begin() as writer, bound_ambient_session(writer):
            assert audit_db.save_draft_batch(run_id, 0, 0, "in flight", [])
            future = pool.submit(audit_db.delete_user_dreaming_history, tenant, user)
            assert deleting.wait(timeout=5)
            with pytest.raises(TimeoutError):
                future.result(timeout=0.15)
        future.result(timeout=5)
    assert audit_db.read_draft_batches(run_id, 0, 0, 1) == []
