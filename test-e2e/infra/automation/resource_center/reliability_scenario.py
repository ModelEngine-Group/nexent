# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real transaction, immutable submission and post-commit delivery proofs."""

import logging
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from sqlalchemy import event, func, select

from contracts.errors.exceptions import ReviewConflictError
from management.db.models import AgentRepository, McpRecord, Notification
from management.db.repository.reviews import REVIEW_MODELS
from infrastructure.rdb.resource_review_model import ResourceReview
from management.services.repository import reviews, review_notifications
from management.db.repository import transactions as repository_transactions


def run_together(*operations):
    start = Barrier(len(operations), timeout=10)

    def run(operation):
        start.wait()
        return operation()

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        return list(pool.map(run, operations))


def concurrent_review_and_submission(fixture):
    for kind, (model, _, _, state_key, _) in REVIEW_MODELS.items():
        with fixture.factory.begin() as session:
            record = fixture.add(session, kind, 900, submitted_user_id=fixture.mine)
            frozen = record.resource_snapshot["payload"]
            session.delete(record)

        def submit(payload):
            return reviews.save_submission(
                kind, 900, fixture.tenant, fixture.mine, ("DEV",), payload,
                version_no=1 if kind == "agent" else None, repository_id=900,
            )

        def submit_replacement():
            try:
                submit({**frozen, "content": "Replacement"})
            except ReviewConflictError as exc:
                return str(exc)
            raise AssertionError("Pending snapshot was replaced")

        first, duplicate = run_together(lambda: submit(frozen), lambda: submit(frozen))
        review_id = first["review_id"]
        assert duplicate["review_id"] == review_id
        same, conflict = run_together(lambda: submit(frozen), submit_replacement)
        assert same["review_id"] == review_id
        assert conflict == "PENDING_REVIEW_EXISTS"
        fixture.review_ids[(kind, 900)] = int(review_id)
        with fixture.factory() as session:
            pending = session.scalars(select(ResourceReview).where(
                ResourceReview.resource_type == kind,
                ResourceReview.source_resource_id == 900,
                ResourceReview.review_status == "pending_review",
            )).all()
            assert [str(row.review_id) for row in pending] == [review_id]
            assert pending[0].resource_snapshot["payload"] == frozen
            before = session.scalar(select(func.count()).select_from(Notification))

        approve, reject = run_together(
            lambda: fixture.decision(kind, 900),
            lambda: fixture.decision(kind, 900, decision="reject"),
        )
        assert sorted((approve.status_code, reject.status_code)) == [200, 409], (
            kind, approve.status_code, approve.text, reject.status_code, reject.text
        )
        winner = approve if approve.status_code == 200 else reject
        status = "approved" if winner is approve else "rejected"
        assert winner.json()["review_id"] == review_id
        assert fixture.get(f"/reviews/{review_id}").json()["status"] == status
        with fixture.factory() as session:
            assert getattr(session.get(model, 900), state_key) == (
                "shared" if status == "approved" else "not_shared"
            )
            assert session.scalar(select(func.count()).select_from(Notification)) == before + 1
        assert fixture.decision(kind, 900, decision="reject").status_code == 409


def concurrent_approval_and_take_down(fixture):
    with fixture.factory.begin() as session:
        previous = fixture.add(session, "agent", 920, status="shared", submitted_user_id=fixture.mine)
        previous_id = previous.review_id
        frozen = previous.resource_snapshot
        previous_reviewed_at = previous.reviewed_at
    pending = reviews.save_submission(
        "agent", 920, fixture.tenant, fixture.mine, ("DEV",),
        {**frozen["payload"], "content": "New revision"}, version_no=1, repository_id=920,
    )
    pending_id = int(pending["review_id"])
    fixture.review_ids[("agent", 920)] = pending_id
    with fixture.factory() as session:
        before = session.scalar(select(func.count()).select_from(Notification).where(
            Notification.resource_type == "resource_review",
            Notification.unique_id == pending_id,
        ))
    approval, take_down = run_together(
        lambda: fixture.decision("agent", 920),
        lambda: fixture.request("PATCH", "/repository/agent/920/status", json={"status": "not_shared"}),
    )
    assert approval.status_code == 200, approval.text
    assert take_down.status_code == 200, take_down.text
    assert fixture.decision("agent", 920).status_code == 409
    assert fixture.get(f"/reviews/{pending_id}").json()["status"] == "approved"
    with fixture.factory() as session:
        listing = session.get(AgentRepository, 920)
        assert listing.status in ("shared", "not_shared")
        assert listing.content == "New revision"
        previous = session.get(ResourceReview, previous_id)
        assert previous.review_status == "approved"
        assert previous.reviewed_at == previous_reviewed_at
        assert previous.resource_snapshot == frozen
        assert session.scalar(select(func.count()).select_from(Notification).where(
            Notification.resource_type == "resource_review",
            Notification.unique_id == pending_id,
        )) == before + 1


def reliability_contract(fixture):
    concurrent_review_and_submission(fixture)
    concurrent_approval_and_take_down(fixture)

    with fixture.factory.begin() as session:
        pending = fixture.add(session, "mcp", 960, submitted_user_id=fixture.mine, published=False)
        pending_id = pending.review_id
        before = session.scalar(select(func.count()).select_from(Notification))
    def fail_link(session, *_):
        if any(isinstance(row, ResourceReview) and row.review_id == pending_id
               and row.review_status == "approved" for row in session.dirty):
            raise RuntimeError("Controlled source-link failure")
    event.listen(fixture.factory.class_, "before_flush", fail_link)
    try:
        try:
            fixture.decision("mcp", 960)
        except RuntimeError as exc:
            assert str(exc) == "Controlled source-link failure"
        else:
            raise AssertionError("Injected publication failure was swallowed")
    finally:
        event.remove(fixture.factory.class_, "before_flush", fail_link)
    with fixture.factory() as session:
        assert session.get(McpRecord, 960).market_id is None
        assert session.get(ResourceReview, pending_id).review_status == "pending_review"
        assert session.scalar(select(func.count()).select_from(Notification)) == before
    assert fixture.decision("mcp", 960).status_code == 200

    logs = []
    class Capture(logging.Handler):
        def emit(self, record):
            logs.append(record.getMessage())
    handler = Capture()
    repository_transactions.logger.addHandler(handler)
    try:
        with fixture.factory.begin() as session:
            fixture.add(session, "agent", 970, submitted_user_id=fixture.mine)
        with patch.object(review_notifications, "create_notification", side_effect=RuntimeError("Controlled delivery failure")) as delivery:
            assert fixture.decision("agent", 970).status_code == 200
            assert fixture.get(f"/reviews/{fixture.review_ids[('agent', 970)]}").json()["status"] == "approved"
            assert fixture.decision("agent", 970).status_code == 409
            assert delivery.call_count == 1
        assert any("notification failed" in value for value in logs)
    finally:
        repository_transactions.logger.removeHandler(handler)

    with fixture.factory.begin() as session:
        pending = fixture.add(session, "agent", 980, submitted_user_id=fixture.mine)
        pending_id = pending.review_id
        before = session.scalar(select(func.count()).select_from(Notification))
    child = """
import os, sys
from sqlalchemy.orm import sessionmaker
from infrastructure.rdb.client import db_client
from management.services.repository import reviews, review_notifications
from management.db.repository import transactions as repository_transactions
from contracts.system.review import ReviewDecisionRequest
engine = db_client.engine.execution_options(schema_translate_map={'nexent':sys.argv[1]})
db_client.session_maker = sessionmaker(bind=engine)
review_notifications.create_notification = lambda **kwargs: os._exit(37)
reviews.decide_repository_review(int(sys.argv[4]),sys.argv[3],sys.argv[2],('ADMIN',),ReviewDecisionRequest(decision='approve'))
raise SystemExit(99)
"""
    result = subprocess.run([sys.executable, "-c", child, fixture.schema, fixture.tenant, fixture.admin, str(pending_id)],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 37, result.stderr[-3000:]
    assert fixture.get(f"/reviews/{pending_id}").json()["status"] == "approved"
    assert fixture.decision("agent", 980).status_code == 409
    with fixture.factory() as session:
        assert session.scalar(select(func.count()).select_from(Notification)) == before
