# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Revocations and cleanup must win against delayed reads and stale publications."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from ops.services.trajectory import step_search
from ops.services.trajectory.projection import Projector
from ops.services.trajectory.step_index import StepIndexWorker
from shared import trajectory_search
from shared.trajectory_search import CONTROL, FOREIGN, OWNER, project, steps, summary
from sqlalchemy import update

from infrastructure.rdb.account_record import UserTenant
from infrastructure.rdb.conversation_record import ConversationMessage

sandbox = trajectory_search.sandbox
search = trajectory_search.search

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-SEARCH-D5-001"), pytest.mark.stage("D5"), pytest.mark.sec]


def revoke(env, user):
    with env.sessions.begin() as session:
        session.execute(update(UserTenant).where(UserTenant.user_id == user).values(delete_flag="Y"))


def test_revoke_during_query_and_replay(sandbox, search, monkeypatch):
    project(sandbox, linked=True)
    allowed = project(sandbox, CONTROL)
    project(sandbox, FOREIGN)
    first = search(page_size=1)
    assert first["execution_count"] == 2
    page = step_search.search_page

    def revoke_before_delivery(*args, **kwargs):
        result = page(*args, **kwargs)
        revoke(sandbox, "owner")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(step_search, "search_page", revoke_before_delivery)
        assert search(expected=409) == "snapshot_reset"
    assert search(page_size=1, cursor=first["next_cursor"], expected=409) == "snapshot_reset"
    assert search(page_size=1, snapshot_id=first["snapshot_id"], expected=409) == "snapshot_reset"
    clean = search()
    assert clean["execution_count"] == clean["unlinked_execution_count"] == 1 and clean["reply_count"] == 0
    assert clean["items"][0]["trajectory_id"] == allowed.trajectory_id
    revoke(sandbox, "ops")
    assert search(page_size=1, cursor=first["next_cursor"], expected=403) == "administrator_required"
    assert search(actor="viewer")["items"] == clean["items"]


def test_reply_revision_must_be_reconfirmed(sandbox, search, monkeypatch):
    project(sandbox, linked=True)
    first = search()
    page = step_search.search_page

    def edit_before_delivery(*args, **kwargs):
        result = page(*args, **kwargs)
        with sandbox.sessions.begin() as session:
            session.get(ConversationMessage, 2).reply_revision += 1
        return result

    with monkeypatch.context() as patch:
        patch.setattr(step_search, "search_page", edit_before_delivery)
        assert search(snapshot_id=first["snapshot_id"], expected=409) == "snapshot_reset"
    assert search()["items"][0]["reply_source"]["reply_revision"] == 2


def test_cleanup_fence_survives_interruption_and_late_publish(sandbox, search, monkeypatch):
    delayed = project(sandbox, age=3)
    key = delayed.trajectory_id
    control = project(sandbox, CONTROL).trajectory_id
    token = search()["snapshot_id"]
    worker = StepIndexWorker(sandbox.reader, sandbox.repo)
    marked, release = Event(), Event()

    def interrupt_after_manifest(owner, ids):
        assert owner == OWNER and ids == [key]
        marked.set()
        assert release.wait(5)
        raise RuntimeError("Simulated crash after marking the archive")

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as pool:
        patch.setattr(sandbox.reader, "expire_callback", interrupt_after_manifest)
        cleanup = pool.submit(sandbox.reader.cleanup, OWNER, before_days=1)
        try:
            assert marked.wait(5)
            assert summary(sandbox, key).step_index_state == "revoking"
            remaining = search()
            assert remaining["execution_count"] == 1 and remaining["items"][0]["trajectory_id"] == control
            assert search(snapshot_id=token, expected=409) == "snapshot_reset"
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="Simulated crash"):
            cleanup.result(timeout=5)
    worker.publish(delayed)
    assert summary(sandbox, key).step_index_state == "revoking"
    Projector(sandbox.reader, sandbox.repo, step_worker=worker).sync(OWNER)
    assert not steps(sandbox, key)
    expired = summary(sandbox, key)
    assert (expired.status, expired.execution_status, expired.capture_status) == ("expired", "completed", "expired")
    assert sandbox.reader.cleanup(OWNER, before_days=1)["deleted_runs"] == 1
    worker.publish(delayed)
    assert not steps(sandbox, key)
    assert search()["items"] == remaining["items"]
    assert steps(sandbox, control)


def test_cleanup_cannot_delete_another_conversation(sandbox, search):
    target = project(sandbox)
    control = project(sandbox, CONTROL)
    sandbox.repo.expire(OWNER, [target.trajectory_id, control.trajectory_id])
    assert not steps(sandbox, target.trajectory_id)
    assert len(steps(sandbox, control.trajectory_id)) == 2
    assert search()["items"][0]["trajectory_id"] == control.trajectory_id
