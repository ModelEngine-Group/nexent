# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from agentos.identity import ServicePrincipal
from agentos.northbound.chat import NorthboundChatPreparation
from fastapi import HTTPException
from runtime.agentos.conversation import preparation as conversation
from runtime.agentos.northbound import preparation as prep
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from infrastructure.rdb import agent_admission as db
from web.server import conversation_submission as submission

ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


@pytest.fixture
def admission(mocker):
    async def direct(task, fn, *args, owner, lane, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(submission, "run_blocking", direct)
    mocker.patch.object(submission, "get_config_snapshot", return_value={"NORTHBOUND_IDEMPOTENCY_TTL_SECONDS": 600})
    mocker.patch.object(submission, "conversation_belongs_to", return_value=True)
    mocker.patch.object(prep, "run_blocking", return_value=(7, 1))
    mocker.patch.object(prep, "check_and_consume_rate_limit")
    mocker.patch.object(prep, "_reserve", side_effect=AssertionError("Explicit keys use durable admission"))
    mocker.patch.object(prep, "NorthboundPreparedChat", side_effect=SimpleNamespace)
    mocker.patch.object(conversation, "_stage_claimed", return_value=object())
    return mocker.patch.object(submission, "claim_conversation_run")


def payload(key="client key", query="hello"):
    return NorthboundChatPreparation(chat={"query": query, "agent_name": "demo"}, idempotency_key=key)


@pytest.mark.asyncio
async def test_completed_retry_returns_original_receipt_without_staging_again(admission):
    admission.side_effect = [
        db.AdmissionClaim(RUN_ID, "pending", None, False, True),
        db.AdmissionClaim(RUN_ID, "admitted", 42, True, False),
    ]
    first = await prep.prepare_northbound_chat(payload(), ACTOR)
    assert first.reservation_key is None
    prep.run_blocking.return_value = (7, 2)
    retry = await prep.prepare_northbound_chat(payload(), ACTOR)
    assert retry.status_code == 200
    assert retry.headers["conversation_id"] == "42"
    assert retry.headers["X-AgentOS-Run-ID"] == RUN_ID
    assert admission.call_args_list[0] == admission.call_args_list[1]
    assert admission.call_args.kwargs == {"retention_seconds": 600}
    conversation._stage_claimed.assert_awaited_once()
    run = conversation._stage_claimed.await_args.args[0]
    assert run.claimed_run_id == RUN_ID
    assert admission.call_args.args[0] == db.conversation_claim_scope("actor", "tenant", run.idempotency_key, northbound=True)
    assert admission.call_args.args[0] != db.conversation_claim_scope("actor", "tenant", run.idempotency_key)


@pytest.mark.asyncio
async def test_pending_conflict_and_distinct_keys(admission):
    admission.side_effect = [
        db.AdmissionClaim(RUN_ID, "pending", None, False, False),
        db.AdmissionRequestConflict(),
        db.AdmissionClaim(RUN_ID, "pending", None, False, True),
    ]
    with pytest.raises(HTTPException) as active:
        await prep.prepare_northbound_chat(payload(), ACTOR)
    assert active.value.status_code == 429
    with pytest.raises(HTTPException) as conflict:
        await prep.prepare_northbound_chat(payload(query="different"), ACTOR)
    assert conflict.value.status_code == 409
    first, second = admission.call_args_list
    assert first.args[0] == second.args[0] and first.args[1] != second.args[1]
    conversation._stage_claimed.assert_not_called()
    await prep.prepare_northbound_chat(payload(key="other"), ACTOR)
    assert admission.call_args.args[0] != first.args[0]
    conversation._stage_claimed.assert_awaited_once()


def test_active_turn_remains_pending_after_admission(mocker):
    session = mocker.patch.object(db, "get_db_session").return_value.__enter__.return_value
    mocker.patch.object(db, "tenant_membership_matches", return_value=True)
    row = SimpleNamespace(delete_flag="N", tenant_id="t", created_by="u", request_sha256="fp",
                          run_id=RUN_ID, status="admitted", prepared_message_index=1,
                          conversation_id=42, journal_available=True)
    session.scalar.side_effect = [None, row]
    claim = db.claim_conversation_run("scope", "fp", "u", "t", retention_seconds=60)
    assert claim.status == "pending" and not claim.acquired
    session.execute.assert_called_once()


@pytest.mark.parametrize("status,age,index,cid,reusable", [
    ("admitted", 5, None, 42, False),
    ("admitted", 60, None, 42, True),
    ("admitted", 90, 1, 42, False),
    ("dispatching", 90, 1, 42, False),
    ("rejected", 1, None, None, True),
    ("rejected", 1, None, 42, False),
    ("pending", 90, None, None, True),
])
def test_retirement_preserves_history_and_fences_active_turns(mocker, status, age, index, cid, reusable):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {db.SCHEMA: None}})
    # Freeze the database clock so SQLite can use the same cutoff as PostgreSQL.
    now = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
    mocker.patch.object(db, "func").now.return_value = now
    try:
        with Session(engine) as session:
            session.execute(text("""CREATE TABLE conversation_run_admission_t (
                scope_sha256 TEXT PRIMARY KEY, run_id TEXT, created_by TEXT, tenant_id TEXT,
                status TEXT, delete_flag TEXT, conversation_id INTEGER, prepared_message_index INTEGER,
                update_time TIMESTAMP
            )"""))
            session.execute(text("""INSERT INTO conversation_run_admission_t VALUES
                ('key', 'original', 'actor', 'tenant', :status, 'N', :cid, :idx, :updated)
            """), {"status": status, "cid": cid, "idx": index, "updated": now - timedelta(seconds=age)})
            db._retire_northbound_claim(session, "key", "actor", "tenant", 60)
            scope, run_id = session.execute(text("SELECT scope_sha256, run_id FROM conversation_run_admission_t")).one()
            assert (scope != "key") is reusable
            assert run_id == "original"
    finally:
        engine.dispose()
