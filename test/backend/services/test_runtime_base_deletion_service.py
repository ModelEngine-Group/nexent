# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""KB-COLLECTION-03: real journal/managed workers never replay an uncertain drop."""

import asyncio
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from agentos.knowledge.collections import CollectionSetup
from agentos.knowledge.deletion import KnowledgeBaseDeleteLookup
from agentos.knowledge.mutation import STATES
from nexent.core.concurrency import (
    LanePolicy,
    ThreadManager,
    clear_default_thread_manager,
    set_default_thread_manager,
)
from nexent.storage.errors import Conflict, DeadlineExceeded, OutcomeUnknown
from nexent.storage.models import DeleteReceipt
from runtime.knowledge_base.collection.deletion import KnowledgeBaseDeletionService
from runtime.knowledge_base.collection.journal import KnowledgeCollectionJournal

from infrastructure.rdb.knowledge_base_deletions import bind_base_deletion_records
from test.backend.services.test_cleanse_jobs import context
from test.backend.services.test_knowledge_ingestion_coordinator import (
    sqlite_threads,  # noqa: F401
)
from test.backend.services.test_runtime_knowledge_base_deletion import (
    journal,  # noqa: F401
)


@pytest.fixture
async def setup(sqlite_threads, journal, mocker):  # noqa: F811
    s = journal
    manager = ThreadManager(service_name='collection-ut', lane_policies={
        'data-process': LanePolicy(name='data-process', max_workers=1, max_queue_size=8,
                                queue_timeout_seconds=1, cancel_grace_seconds=1, shutdown_grace_seconds=2),
    })
    manager.start()
    set_default_thread_manager(manager)
    client = SimpleNamespace(authorize_knowledge_base_deletion=AsyncMock(return_value=s.grant))
    vectors = Mock()
    vectors.delete_empty_collection.return_value = DeleteReceipt('drop', True)
    vectors.collection_exists.return_value = False
    counts = {'open': 0, 'close': 0}
    contexts = []

    @contextmanager
    def ports(actor, grant, *, context):
        assert actor == s.actor and grant == s.grant
        context.remaining()
        contexts.append(context)
        records = bind_base_deletion_records(s.records.scope, s.engine)
        counts['open'] += 1
        try:
            yield records, vectors
        finally:
            records.close()
            counts['close'] += 1

    verify = mocker.patch('runtime.knowledge_base.ports.base_deletion.verify_native_collection', return_value=False)
    native = Mock(return_value=True)
    service = KnowledgeBaseDeletionService(client, ports=ports, native_absent=native)
    try:
        yield SimpleNamespace(**locals())
    finally:
        clear_default_thread_manager(manager)
        assert not (await manager.shutdown(timeout=2)).stuck_execution_ids
        assert counts['open'] == counts['close']


async def test_success_is_durable_and_repeated_delete_does_not_touch_vectors(setup):
    s = setup
    state = await s.service.delete(s.s.request, s.s.actor)
    assert state.status == 'deleted' and state.physical_cleanup_complete
    assert await s.service.delete(s.s.request, s.s.actor) == state
    lookup = KnowledgeBaseDeleteLookup(knowledge_id=1, job_id=state.job_id)
    assert await s.service.inspect(lookup, s.s.actor) == state
    s.vectors.delete_empty_collection.assert_called_once()
    s.vectors.collection_exists.assert_not_called()
    s.native.assert_called_once()
    assert s.native.call_args.kwargs["remove"] is True


async def test_uncertain_drop_only_observes_and_never_replays(setup):
    s = setup
    s.vectors.delete_empty_collection.side_effect = OutcomeUnknown()
    with pytest.raises(OutcomeUnknown):
        await s.service.delete(s.s.request, s.s.actor)
    s.vectors.collection_exists.return_value = True
    pending = await s.service.delete(s.s.request, s.s.actor)
    assert pending.status == 'cleanup_pending' and not pending.physical_cleanup_complete
    s.vectors.collection_exists.return_value = False
    state = await s.service.inspect(KnowledgeBaseDeleteLookup(knowledge_id=1, job_id=pending.job_id), s.s.actor)
    assert state.status == 'deleted'
    assert s.vectors.delete_empty_collection.call_count == 1
    assert s.vectors.collection_exists.call_count == 2
    s.native.assert_called_once()
    assert s.native.call_args.kwargs["remove"] is False


async def test_uncertain_native_drop_waits_for_exact_absence_without_replay(setup):
    s = setup
    s.native.side_effect = [OutcomeUnknown(), False, True]
    with pytest.raises(OutcomeUnknown):
        await s.service.delete(s.s.request, s.s.actor)
    state = await s.service.delete(s.s.request, s.s.actor)
    assert state.status == 'cleanup_pending'
    lookup = KnowledgeBaseDeleteLookup(knowledge_id=1, job_id=state.job_id)
    assert (await s.service.inspect(lookup, s.s.actor)).physical_cleanup_complete
    assert [call.kwargs["remove"] for call in s.native.call_args_list] == [True, False, False]
    s.vectors.delete_empty_collection.assert_called_once()


async def test_changed_grant_cannot_commit_terminal(setup):
    s = setup
    s.client.authorize_knowledge_base_deletion.side_effect = [s.s.grant, s.s.grant.model_copy(update={'collection': 'other'})]
    with pytest.raises(Conflict):
        await s.service.delete(s.s.request, s.s.actor)
    assert s.vectors.delete_empty_collection.call_count == 1


async def test_parent_deadline_cancels_http_before_any_storage_work(setup, caplog):
    s = setup
    ended = []

    async def hanging(*args):
        try:
            await asyncio.Event().wait()
        finally:
            ended.append(True)

    s.client.authorize_knowledge_base_deletion.side_effect = hanging
    with pytest.raises(DeadlineExceeded):
        await s.service.delete(s.s.request, s.s.actor, context=replace(context(), deadline=monotonic() + .05))
    assert ended == [True] and s.counts['open'] == 0
    assert len(caplog.records) == 1 and caplog.records[0].levelname == 'WARNING'
    s.vectors.delete_empty_collection.assert_not_called()


async def test_late_physical_return_cannot_commit_after_timeout(setup):
    s = setup
    started, released = Event(), Event()

    def slow(*args, **kwargs):
        started.set()
        assert released.wait(2)
        kwargs['context'].remaining()
        return DeleteReceipt('drop', True)

    s.vectors.delete_empty_collection.side_effect = slow
    try:
        with pytest.raises(DeadlineExceeded):
            await s.service.delete(s.s.request, s.s.actor, context=replace(context(), deadline=monotonic() + .1))
        assert started.is_set()
    finally:
        released.set()
    s.vectors.collection_exists.return_value = True
    pending = await s.service.delete(s.s.request, s.s.actor)
    assert pending.status == 'cleanup_pending' and not pending.physical_cleanup_complete
    assert s.vectors.delete_empty_collection.call_count == 1


def _interrupted_setup(s, *, native=True, ended=True, operation='ensure'):
    marker = CollectionSetup(
        operation_id='create-1', actor_id=s.actor.user_id, resource_revision='a' * 64,
        dimensions=3 if operation == 'ensure' else None, operation=operation,
        native_documents=native, phase='reserved', writer_ended=False,
    )
    marker_journal = KnowledgeCollectionJournal(s.records, 1)
    marker_journal.reserve(marker, context=context())
    marker_journal.begin(marker.operation_id, context=context())
    marker_journal.unknown(marker.operation_id, writer_ended=ended, context=context())
    return marker_journal


async def test_exact_native_setup_can_be_confirmed_only_for_an_authorized_delete(setup):
    s = setup
    marker_journal = await asyncio.to_thread(_interrupted_setup, s.s)
    s.verify.return_value = True
    state = await s.service.delete(s.s.request, s.s.actor)
    assert state.physical_cleanup_complete
    assert await asyncio.to_thread(marker_journal.inspect, context=context()) is None
    assert (await s.service.delete(s.s.request, s.s.actor)) == state
    resource = SimpleNamespace(knowledge_id=s.s.grant.knowledge_id, collection=s.s.grant.collection,
                               resource_tenant_id=s.s.actor.tenant_id)
    s.verify.assert_called_once_with(s.s.actor, resource, 3, context=s.contexts[0])
    s.native.assert_called_once()


@pytest.mark.parametrize('options', [
    {'native': False}, {'ended': False}, {'native': False, 'operation': 'delete_source'}, {},
])
async def test_ambiguous_setup_never_allows_a_drop(setup, options):
    s = setup
    marker_journal = await asyncio.to_thread(_interrupted_setup, s.s, **options)
    before = await asyncio.to_thread(marker_journal.inspect, context=context())
    with pytest.raises(Conflict):
        await s.service.delete(s.s.request, s.s.actor)
    assert await asyncio.to_thread(marker_journal.inspect, context=context()) == before
    assert s.verify.call_count == (0 if options else 1)
    s.vectors.delete_empty_collection.assert_not_called()
    s.native.assert_not_called()


def test_new_setup_during_verification_keeps_its_fence(journal):  # noqa: F811
    marker = _interrupted_setup(journal)
    before = marker.inspect(context=context())
    changed = before.model_copy(update={'operation_id': 'new-operation'})

    def replace_setup(*args, context):
        with journal.records.transaction(context=context) as tx:
            row = marker.chunks._locked_state(tx, context)
            marker.chunks._patch(tx, STATES, row, {'collection_setup': changed.model_dump(mode='json')}, context)
        return True

    with pytest.raises(Conflict):
        journal.policy.reserve(journal.request, context=context(), verify_setup=replace_setup)
    assert marker.inspect(context=context()) == changed


def test_confirmed_setup_remains_fenced_if_deletion_cannot_reserve(journal, monkeypatch):  # noqa: F811
    marker = _interrupted_setup(journal)
    before = marker.inspect(context=context())
    check_writers = Mock(side_effect=Conflict())
    monkeypatch.setattr(journal.policy, 'ready', check_writers)
    with pytest.raises(Conflict):
        journal.policy.reserve(journal.request, context=context(), verify_setup=Mock(return_value=True))
    check_writers.assert_called_once()
    assert marker.inspect(context=context()) == before
