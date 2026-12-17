# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise Dreaming checkpoints and carryover on PostgreSQL."""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from shared.postgres import apply_product_postgres_env

apply_product_postgres_env()

from infrastructure.rdb.client import db_client
from management.db.memory import dreaming as audit_db
from management.db.models import (
    AgentInfo, ConversationRecord, MemoryDreamingAudit, MemoryDreamingDecision,
    MemoryLongTermVersion, MemoryRecord, MemoryRetrievalHit, MemoryUserConfig,
)
from management.services.memory.dreaming import service as dreaming
from nexent.memory.dreaming import DreamingSummarizationOutput


@pytest.fixture
def storage(monkeypatch):
    schema = "dreaming_window_" + uuid4().hex
    base = db_client.engine
    engine = base.execution_options(schema_translate_map={"nexent": schema})
    factory = sessionmaker(bind=engine)
    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
            for model in (
                AgentInfo, ConversationRecord, MemoryRecord, MemoryRetrievalHit, MemoryUserConfig,
                MemoryDreamingAudit, MemoryDreamingDecision, MemoryLongTermVersion,
            ):
                model.__table__.create(connection)
        monkeypatch.setattr(db_client, "session_maker", factory)
        yield factory
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        with base.connect() as connection:
            assert connection.scalar(text("SELECT to_regnamespace(:schema)"), {"schema": schema}) is None


@pytest.mark.case_id("MEM-DREAMING-D3-001")
@pytest.mark.stage("D3")
def test_dreaming_carries_unprocessed_evidence(storage, monkeypatch):
    monkeypatch.setattr(dreaming, "dreaming_allowed", lambda *_: True)
    monkeypatch.setattr(dreaming, "source_agent_allows_memory", lambda *_: True)
    monkeypatch.setattr(dreaming, "get_user_configs", lambda *_: {"MEMORY_SWITCH": "Y"})
    monkeypatch.setattr(dreaming, "DREAMING_BATCH_EVIDENCE_TOKENS", 45)
    monkeypatch.setattr(dreaming, "DREAMING_RUN_EVIDENCE_TOKENS", 45)
    now = datetime(2026, 12, 17, 10)
    monkeypatch.setattr(dreaming, "_utcnow", lambda: now)
    tenant, user, agent = "tenant", "owner", "7"

    def seed(created):
        with storage.begin() as session:
            row = MemoryRecord(
                tenant_id=tenant, user_id=user, agent_id=agent, layer="agent", memory_type="short_term",
                status="active", content="I prefer working near a window.", create_time=created,
                idempotency_key=uuid4().hex,
            )
            session.add(row)
            session.flush()
            return row.memory_id

    def summarize(request):
        prior = request.prior_markdown or "## Workspace preferences"
        bullets = "\n".join(f"- {unit.content}" for unit in request.units if unit.is_new)
        return DreamingSummarizationOutput(markdown=f"{prior}\n\n{bullets}")

    def run():
        return service.run(
            tenant_id=tenant, user_id=user, agent_id=agent,
            min_score=0, min_recall_count=0, min_unique_queries=0,
        )

    recent = {seed(now - timedelta(days=1)) for _ in range(14)}
    old = seed(now - timedelta(days=8))
    recalled = seed(now - timedelta(days=20))
    service = dreaming.MemoryDreamingService(record_service=object(), summarizer=summarize)
    first = run()
    stored = {int(value) for value in first["version"]["evidence_ids"]}
    assert len(stored) == 1 and stored <= recent
    first_boundary = now
    assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (first_boundary, recent - stored)

    now += timedelta(days=1)
    with monkeypatch.context() as failing:
        def unavailable(*args, **kwargs):
            raise RuntimeError("Controlled database disconnect")
        failing.setattr(dreaming.memory_retrieval_hit_db, "aggregate_dreaming_stats", unavailable)
        with pytest.raises(dreaming.DreamingRunError):
            run()
    assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (first_boundary, recent - stored)

    fresh = seed(first_boundary)
    with storage.begin() as session:
        session.add(MemoryRetrievalHit(
            tenant_id=tenant, user_id=user, agent_id=agent, memory_id=recalled,
            occurred_at=first_boundary, query_hash="new", retrieval_score=1.0,
        ))
    monkeypatch.setattr(dreaming, "DREAMING_BATCH_EVIDENCE_TOKENS", 250)
    monkeypatch.setattr(dreaming, "DREAMING_RUN_EVIDENCE_TOKENS", 1000)
    final = run()
    accepted = {int(value) for value in final["version"]["evidence_ids"]}
    assert final["promoted_count"] == len(recent) - 1 + 2
    assert accepted == recent | {fresh, recalled}
    assert old not in accepted
    assert final["version"]["generation_audit"]["attempts"] > 1
    assert audit_db.read_evidence_checkpoint(tenant, user, agent) == (now, set())
