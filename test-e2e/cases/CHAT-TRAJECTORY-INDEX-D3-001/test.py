# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Compare the production Ops search with an independent, real Elasticsearch projection."""

from collections import Counter
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from sqlalchemy import func, update

# isort: split
from infrastructure.rdb.account_record import UserTenant
from infrastructure.rdb.trajectory.models import (
    TrajectoryExecution,
    TrajectoryStepReplica,
)
from infrastructure.rdb.trajectory.repository import STEP_INDEX_VERSION
from infrastructure.trajectory_index.base import IndexUnavailable
from infrastructure.trajectory_index.elasticsearch import ElasticsearchStepIndex

# isort: split
from ops.db.trajectory.replication import claim, documents, finish
from ops.services.trajectory import step_search
from ops.services.trajectory.index_providers import create_step_index
from ops.services.trajectory.replication import StepReplicaWorker, target_id
from ops.services.trajectory.step_index import StepIndexWorker
from shared import trajectory_index_es, trajectory_search
from shared.trajectory_search import CONTROL, FOREIGN, OWNER, SENTINEL, project, steps

isolated_step_es = trajectory_index_es.isolated_step_es
sandbox = trajectory_search.sandbox
search = trajectory_search.search

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-INDEX-D3-001"), pytest.mark.stage("D3")]

ALLOWED_FIELDS = {
    "tenant_id",
    "trajectory_id",
    "revision",
    "step_id",
    "agent_id",
    "agent_version_no",
    "tool_name",
    "started_us",
    "dispatched",
    "step_status",
    "recovered",
    "same_target",
    "parameters_changed",
    "result_changed",
}


@pytest.fixture
def replica(isolated_step_es, sandbox, monkeypatch):
    name = "nexent-trajectory-steps-" + uuid4().hex
    client = Elasticsearch(isolated_step_es, request_timeout=10, max_retries=0)
    provider = create_step_index(
        SimpleNamespace(
            TRAJECTORY_STEP_SEARCH_ENABLED=True,
            TRAJECTORY_STEP_INDEX_BACKEND="elasticsearch",
            TRAJECTORY_STEP_INDEX_URL=isolated_step_es,
            TRAJECTORY_STEP_INDEX_API_KEY=None,
            TRAJECTORY_STEP_INDEX_NAME=name,
        )
    )
    assert isinstance(provider, ElasticsearchStepIndex)
    completed, failed = [], []
    original = provider.search

    def observe(tenant_id, filters, *, limit):
        try:
            ids = original(tenant_id, filters, limit=limit)
        except IndexUnavailable:
            failed.append(tenant_id)
            raise
        completed.append((tenant_id, set(ids)))
        return ids

    monkeypatch.setattr(provider, "search", observe)
    try:
        yield SimpleNamespace(
            client=client,
            name=name,
            provider=provider,
            worker=StepReplicaWorker(provider),
            completed=completed,
            failed=failed,
        )
    finally:
        sandbox.service.step_index = None
        try:
            if client.indices.exists(index=name):
                client.indices.delete(index=name)
            assert not client.indices.exists(index=name)
        finally:
            try:
                provider.close()
            finally:
                client.close()


def external_counts(replica):
    data = replica.client.search(index=replica.name, size=50, track_total_hits=True)
    rows = [hit["_source"] for hit in data["hits"]["hits"]]
    assert data["hits"]["total"] == {"value": len(rows), "relation": "eq"}
    for row in rows:
        assert set(row) <= ALLOWED_FIELDS
        assert SENTINEL not in str(row)
    return Counter(row["trajectory_id"] for row in rows)


def synchronize(replica, expected):
    # A worker tick may process a bounded subset. Successful repeats must be idempotent.
    for _ in range(10):
        replica.worker.tick()
        if external_counts(replica) == expected:
            return
    assert external_counts(replica) == expected


def comparable(page):
    return {key: value for key, value in page.items() if key not in {"snapshot_id", "next_cursor"}}


def receipt(sandbox, key):
    with sandbox.sessions() as session:
        return session.get(TrajectoryStepReplica, key.revision)


def expire_lease(sandbox, job):
    with sandbox.sessions.begin() as session:
        row = session.get(TrajectoryStepReplica, job.key.revision)
        assert row.lease_token == job.token and row.confirmed_at is None
        row.retry_at = func.now() - timedelta(seconds=1)


def revoke_owner(sandbox):
    with sandbox.sessions.begin() as session:
        session.execute(
            update(UserTenant)
            .where(UserTenant.tenant_id == OWNER.tenant_id, UserTenant.user_id == OWNER.owner_user_id)
            .values(delete_flag="Y")
        )


def test_backfill_and_match_local_search(sandbox, search, replica):
    first = project(sandbox, linked=True, detailed=True).trajectory_id
    other_version = project(sandbox, linked=True, version=8).trajectory_id
    independent = project(sandbox, CONTROL).trajectory_id
    foreign = project(sandbox, FOREIGN).trajectory_id
    queries = [
        {},
        {"agent_version_no": 8},
        {"agent_version_no": 7, "behavior": "rejected"},
        {"behavior": "failed"},
        {"behavior": "recovered"},
        {"behavior": "repeated"},
        {"behavior": "repeated", "started_from": (sandbox.now + timedelta(microseconds=6001)).isoformat()},
        {"actor": "ops2"},
        {"tool_name": "missing"},
    ]
    local = [comparable(search(**params)) for params in queries]
    assert local[0]["execution_count"] == 3 and local[0]["step_count"] == 7
    assert local[0]["dispatch_count"] == 6 and local[0]["reply_count"] == 1
    assert local[0]["unlinked_execution_count"] == 1
    assert {row["trajectory_id"] for row in local[0]["items"]} == {first, other_version, independent}
    assert [row["trajectory_id"] for row in local[-2]["items"]] == [foreign]

    sandbox.service.step_index = replica.provider
    expected = {first: 5, other_version: 1, independent: 1, foreign: 1}
    synchronize(replica, expected)
    replica.worker.tick()
    assert external_counts(replica) == expected
    for params, baseline in zip(queries, local, strict=True):
        before = len(replica.completed)
        page = search(**params)
        assert comparable(page) == baseline
        assert len(replica.completed) > before
        tenant = FOREIGN.tenant_id if params.get("actor") == "ops2" else OWNER.tenant_id
        assert replica.completed[-1] == (tenant, {row["trajectory_id"] for row in baseline["items"]})
    assert not replica.failed


def test_candidates_restrict_only_acknowledged_runs(sandbox, search, replica, monkeypatch):
    first = project(sandbox).trajectory_id
    second = project(sandbox, version=8).trajectory_id
    sandbox.service.step_index = replica.provider
    synchronize(replica, {first: 1, second: 1})
    pending = project(sandbox, CONTROL).trajectory_id
    baseline = search()
    assert {row["trajectory_id"] for row in baseline["items"]} == {first, second, pending}
    original = replica.provider.search

    # A deliberately narrower ES query distinguishes actual candidate filtering from an ignored response.
    def narrow(tenant_id, filters, *, limit):
        return original(tenant_id, replace(filters, agent_version_no=8), limit=limit)

    with monkeypatch.context() as patch:
        patch.setattr(replica.provider, "search", narrow)
        restricted = search()
    assert replica.completed[-1] == (OWNER.tenant_id, {second})
    assert {row["trajectory_id"] for row in restricted["items"]} == {second, pending}
    assert restricted["execution_count"] == restricted["step_count"] == 2
    assert comparable(search()) == comparable(baseline)


def test_partial_delivery_replayed_after_lease_expiry(sandbox, search, replica):
    run = project(sandbox, detailed=True).trajectory_id
    sandbox.service.step_index = replica.provider
    target = target_id(replica.provider, create=True)
    (interrupted,) = claim(target)
    partial = [doc for doc in documents(interrupted) if not doc.dispatched]
    assert len(partial) == 1
    replica.provider.upsert(interrupted.key, partial)
    assert external_counts(replica) == {run: 1}
    assert not list(claim(target))
    local = search(behavior="repeated")
    assert replica.completed[-1] == (OWNER.tenant_id, set())
    assert [row["trajectory_id"] for row in local["items"]] == [run]

    expire_lease(sandbox, interrupted)
    finish(interrupted)
    assert receipt(sandbox, interrupted.key).confirmed_at is None
    (retry,) = claim(target)
    assert retry.key == interrupted.key and retry.token != interrupted.token
    finish(interrupted)
    assert not documents(interrupted)
    current = receipt(sandbox, retry.key)
    assert current.confirmed_at is None and current.lease_token == retry.token

    # Lose the acknowledgement after a complete write, then replay all steps through the worker.
    replica.provider.upsert(retry.key, documents(retry))
    assert external_counts(replica) == {run: 5}
    expire_lease(sandbox, retry)
    assert replica.worker.tick() == 1
    assert receipt(sandbox, retry.key).confirmed_at is not None
    assert external_counts(replica) == {run: 5}
    assert comparable(search(behavior="repeated")) == comparable(local)
    assert replica.completed[-1] == (OWNER.tenant_id, {run})


def test_pending_and_unavailable_index_recovers_after_recreation(sandbox, search, replica):
    first = project(sandbox).trajectory_id
    sandbox.service.step_index = replica.provider
    synchronize(replica, {first: 1})
    previous = replica.provider.generation()
    second = project(sandbox, CONTROL).trajectory_id
    assert external_counts(replica) == {first: 1}
    pending = search()
    assert {item["trajectory_id"] for item in pending["items"]} == {first, second}
    assert pending["execution_count"] == pending["step_count"] == 2
    first_page = search(page_size=1)
    assert first_page["next_cursor"]
    synchronize(replica, {first: 1, second: 1})

    # Force a real Elasticsearch read error without interrupting PostgreSQL or its locks.
    replica.client.indices.put_settings(index=replica.name, settings={"index.blocks.read": True})
    try:
        assert comparable(search()) == comparable(pending)
        last_page = search(page_size=1, cursor=first_page["next_cursor"])
        assert last_page["snapshot_id"] == first_page["snapshot_id"] and last_page["next_cursor"] is None
        assert first_page["items"] + last_page["items"] == pending["items"]
        assert replica.failed == [OWNER.tenant_id, OWNER.tenant_id]
        assert steps(sandbox, first) and steps(sandbox, second)
    finally:
        replica.client.indices.put_settings(index=replica.name, settings={"index.blocks.read": False})

    replica.client.indices.delete(index=replica.name)
    assert comparable(search()) == comparable(pending)
    assert not replica.client.indices.exists(index=replica.name)
    assert replica.provider.generation(create=True) != previous
    assert not external_counts(replica)
    assert comparable(search()) == comparable(pending)
    synchronize(replica, {first: 1, second: 1})
    assert comparable(search()) == comparable(pending)
    assert replica.completed[-1] == (OWNER.tenant_id, {first, second})


def test_late_delete_preserves_new_revision(sandbox, search, replica):
    batch = project(sandbox)
    run = batch.trajectory_id
    sandbox.service.step_index = replica.provider
    synchronize(replica, {run: 1})
    with sandbox.sessions.begin() as session:
        session.get(TrajectoryExecution, run).index_version = STEP_INDEX_VERSION - 1
    StepIndexWorker(sandbox.reader, sandbox.repo).publish(batch)
    jobs = list(claim(target_id(replica.provider)))
    (previous,) = [job for job in jobs if job.removing]
    (current,) = [job for job in jobs if not job.removing]
    assert previous.key.revision != current.key.revision
    replica.provider.upsert(current.key, documents(current))
    finish(current)
    assert receipt(sandbox, current.key).confirmed_at is not None
    assert external_counts(replica) == {run: 2}
    replica.provider.delete(replace(previous.key, tenant_id=FOREIGN.tenant_id))
    replica.provider.delete(replace(previous.key, trajectory_id=str(uuid4())))
    assert external_counts(replica) == {run: 2}
    replica.provider.delete(previous.key)
    replica.provider.delete(previous.key)
    finish(previous)
    assert receipt(sandbox, previous.key) is None
    assert external_counts(replica) == {run: 1}
    (hit,) = replica.client.search(index=replica.name)["hits"]["hits"]
    assert hit["_source"]["revision"] == current.key.revision
    assert [row["trajectory_id"] for row in search()["items"]] == [run]
    assert replica.completed[-1] == (OWNER.tenant_id, {run})


def test_revocation_during_delivery_prevents_confirmation(sandbox, search, replica, monkeypatch):
    run = project(sandbox).trajectory_id
    sandbox.service.step_index = replica.provider
    original = replica.provider.upsert
    written = []

    def revoke_after_write(key, batch):
        original(key, batch)
        revoke_owner(sandbox)
        written.append(key)

    with monkeypatch.context() as patch:
        patch.setattr(replica.provider, "upsert", revoke_after_write)
        replica.worker.tick()
    (key,) = written
    assert external_counts(replica) == {run: 1}
    assert receipt(sandbox, key).confirmed_at is None
    page = search()
    assert replica.completed[-1] == (OWNER.tenant_id, {run})
    assert page["items"] == [] and page["execution_count"] == page["step_count"] == page["reply_count"] == 0
    synchronize(replica, {})
    assert receipt(sandbox, key) is None


def test_operations_finishing_after_lease_and_visibility_changes(sandbox, search, replica):
    run = project(sandbox).trajectory_id
    sandbox.service.step_index = replica.provider
    target = target_id(replica.provider, create=True)
    (write,) = claim(target)
    batch = documents(write)
    revoke_owner(sandbox)
    expire_lease(sandbox, write)
    assert replica.worker.tick() == 1
    assert receipt(sandbox, write.key) is None

    # An in-flight request finishes after another worker has removed its receipt.
    replica.provider.upsert(write.key, batch)
    finish(write)
    assert external_counts(replica) == {run: 1}
    assert search()["items"] == []
    assert receipt(sandbox, write.key).confirmed_at is None
    (removal,) = claim(target)
    assert removal.removing
    expire_lease(sandbox, removal)
    assert replica.worker.tick() == 1
    assert not external_counts(replica)

    # Restore the same membership and publish before the older delete completes.
    with sandbox.sessions.begin() as session:
        session.execute(update(UserTenant).where(UserTenant.user_id == OWNER.owner_user_id).values(delete_flag="N"))
    synchronize(replica, {run: 1})
    assert receipt(sandbox, write.key).confirmed_at is not None
    replica.provider.delete(removal.key)
    finish(removal)
    assert not external_counts(replica)
    assert receipt(sandbox, write.key).confirmed_at is None
    assert [row["trajectory_id"] for row in search()["items"]] == [run]
    synchronize(replica, {run: 1})
    assert receipt(sandbox, write.key).confirmed_at is not None


def test_revoked_and_expired_external_hits_are_filtered_then_removed(sandbox, search, replica, monkeypatch):
    revoked = project(sandbox, linked=True).trajectory_id
    expired = project(sandbox, CONTROL, age=3).trajectory_id
    control = project(sandbox, CONTROL).trajectory_id
    foreign = project(sandbox, FOREIGN).trajectory_id
    sandbox.service.step_index = replica.provider
    before = {revoked: 1, expired: 1, control: 1, foreign: 1}
    synchronize(replica, before)
    token = search(page_size=1)["next_cursor"]
    assert token
    page = step_search.search_page

    def revoke_before_delivery(*args, **kwargs):
        result = page(*args, **kwargs)
        revoke_owner(sandbox)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(step_search, "search_page", revoke_before_delivery)
        assert search(expected=409) == "snapshot_reset"
    assert search(page_size=1, cursor=token, expected=409) == "snapshot_reset"
    assert sandbox.reader.cleanup(CONTROL, before_days=1)["deleted_runs"] == 1
    assert external_counts(replica) == before

    visible = search()
    assert replica.completed[-1] == (OWNER.tenant_id, {revoked, expired, control})
    assert visible["execution_count"] == visible["step_count"] == visible["unlinked_execution_count"] == 1
    assert visible["reply_count"] == 0 and visible["next_cursor"] is None
    assert [row["trajectory_id"] for row in visible["items"]] == [control]
    synchronize(replica, {control: 1, foreign: 1})
    assert comparable(search()) == comparable(visible)
    assert replica.completed[-1] == (OWNER.tenant_id, {control})
    assert [row["trajectory_id"] for row in search(actor="ops2")["items"]] == [foreign]
