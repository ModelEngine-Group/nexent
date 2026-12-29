# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""UT-BE-DPR-KB-PARENT-01/02/03/04: durable parent ordering and no replay."""

import asyncio
from contextlib import contextmanager
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agentos.errors import RuntimeServiceTimeoutError, RuntimeUpstreamError
from contracts.knowledge.admission import KNOWLEDGE_ADMISSION_DATASET as KB
from contracts.knowledge.admission import UPLOAD_ADMISSION_DATASET as FILES
from contracts.knowledge.admission import KnowledgeBaseDeletionIntent
from agentos.knowledge.deletion import (
    KnowledgeBaseDeleteState,
    knowledge_base_deletion_id,
)
from contracts.knowledge.deletion import KnowledgeDeletionIntent
from management.services.knowledge_base.base_deletion.execute import (
    KnowledgeBaseDeletionJournal,
    request_knowledge_base_deletion,
)
from management.services.knowledge_base.base_deletion.coordinator import (
    KnowledgeBaseDeletionCoordinator,
)
from management.services.knowledge_base.deletion.selection import DeletionSourceUnverified
from nexent.storage.errors import Conflict, ScopeDenied
from nexent.storage.models import FieldPatch, Page, Revision, WriteOutcome, WriteReceipt

from test.backend.services.test_cleanse_authorization import resources  # noqa: F401
from test.backend.services.test_cleanse_jobs import context
from test.backend.services.test_knowledge_ingestion_coordinator import (
    sqlite_threads,  # noqa: F401
)
from test.backend.services.test_knowledge_upload_admission import (
    admission,  # noqa: F401
)


@pytest.fixture
def parent(sqlite_threads, admission, monkeypatch):  # noqa: F811
    s = admission

    @contextmanager
    def ports(actor, *, context):
        assert actor == s.actor
        context.remaining()
        yield s.records, s.authorized

    async def blocking(name, fn, *args, **kwargs):
        kwargs.pop('lane')
        kwargs.pop('owner')
        return await asyncio.to_thread(fn, *args, **kwargs)

    monkeypatch.setattr('management.services.knowledge_base.base_deletion.coordinator.run_blocking', blocking)
    client = SimpleNamespace(delete_knowledge_base=AsyncMock(), inspect_knowledge_base_deletion=AsyncMock())
    files = SimpleNamespace(request=AsyncMock())
    coordinator = KnowledgeBaseDeletionCoordinator(files, client, ports=ports)
    # Final metadata has its own actual-SI test group; isolate this parent/RPC boundary.
    monkeypatch.setattr(coordinator, '_finalize', lambda row, actor, context: row)
    journal = KnowledgeBaseDeletionJournal(s.records, s.authorized, s.actor)

    def admit():
        return request_knowledge_base_deletion(s.records, s.authorized, 'kb-one', s.actor, context=context())

    def completed(payload):
        return KnowledgeBaseDeleteState(knowledge_id=1,
                                       job_id=knowledge_base_deletion_id(payload, 'tenant-a', 'user-a'),
                                       status='deleted', physical_cleanup_complete=True)

    async def delete(payload, **kwargs):
        # This is observed at the actual RPC boundary, before any reply.
        current = await asyncio.to_thread(s.records.get, KB, 1, context=context())
        assert current['deletion_request']['phase'] == 'collection_submitting'
        return completed(payload)

    client.delete_knowledge_base.side_effect = delete
    return SimpleNamespace(**locals())


def test_old_snapshot_defaults_to_files_and_phase_transition_is_cas(parent):
    p = parent
    row = p.admit()
    old = {key: value for key, value in row['deletion_request'].items() if key != 'phase'}
    assert KnowledgeBaseDeletionIntent.model_validate(old).phase == 'files'
    submitted, payload = p.journal.begin_collection(row, context=context())
    assert submitted['deletion_request']['phase'] == 'collection_submitting'
    assert submitted['version'] == row['version'] + 1
    assert p.journal.lookup(submitted).job_id == p.completed(payload).job_id
    with pytest.raises(Conflict):
        p.journal.begin_collection(row, context=context())
    ready = p.journal.observe_collection(submitted, p.completed(payload), context=context())
    assert ready['deletion_request']['phase'] == 'metadata_pending'
    assert ready['delete_flag'] == 'N'
    with pytest.raises(Conflict):
        p.journal.begin_collection(ready, context=context())


def test_collection_reservation_requires_every_full_file_terminal(parent):
    p, s = parent, parent.s
    s.service.admit([s.spec(object_name=None, bucket_name=None)], context=context())
    s.records.patch(FILES, 'a' * 32, FieldPatch(set_values={'status': 'FAILED'}), expected=None, context=context())
    row = p.admit()
    with pytest.raises(Conflict):
        p.journal.begin_collection(row, context=context())
    assert s.records.get(KB, 1, context=context()) == row


@pytest.mark.parametrize('field,value', [('knowledge_id', 2), ('job_id', 'f' * 32)])
def test_foreign_collection_reply_never_advances(parent, field, value):
    p = parent
    row, payload = p.journal.begin_collection(p.admit(), context=context())
    state = p.completed(payload).model_copy(update={field: value})
    with pytest.raises(ScopeDenied):
        p.journal.observe_collection(row, state, context=context())
    assert p.s.records.get(KB, 1, context=context()) == row


def test_pending_collection_does_not_advance_and_revocation_blocks_terminal(parent):
    p = parent
    row, payload = p.journal.begin_collection(p.admit(), context=context())
    state = p.completed(payload)
    pending = state.model_copy(update={'status': 'cleanup_pending', 'physical_cleanup_complete': False})
    assert p.journal.observe_collection(row, pending, context=context()) == row
    p.s.update('cleanse_memberships', delete_flag='Y')
    with pytest.raises(ScopeDenied):
        p.journal.observe_collection(row, state, context=context())
    assert p.s.records.get(KB, 1, context=context()) == row


def test_empty_kb_persists_submission_before_one_standard_rpc(parent):
    p = parent
    result = asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert result['deletion_request']['phase'] == 'metadata_pending'
    assert result['delete_flag'] == 'N'
    p.client.delete_knowledge_base.assert_awaited_once()
    p.client.inspect_knowledge_base_deletion.assert_not_awaited()
    again = asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert again == result
    p.client.delete_knowledge_base.assert_awaited_once()


def test_admitted_web_request_advances_without_a_second_admission(parent):
    p = parent
    admitted = asyncio.run(p.coordinator.admit_request('kb-one', p.s.actor))
    assert admitted['deletion_request']['phase'] == 'files'
    p.client.delete_knowledge_base.assert_not_awaited()

    resumed = asyncio.run(p.coordinator.resume_request('kb-one', admitted['knowledge_id'], p.s.actor))
    assert resumed['deletion_request']['phase'] == 'metadata_pending'
    p.client.delete_knowledge_base.assert_awaited_once()


def test_explicit_missing_collection_job_resumes_same_admission(parent):
    p = parent
    completed = p.client.delete_knowledge_base.side_effect
    p.client.delete_knowledge_base.side_effect = RuntimeServiceTimeoutError('lost')
    pending = asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert pending['deletion_request']['phase'] == 'collection_submitting'
    p.client.delete_knowledge_base.side_effect = completed
    p.client.inspect_knowledge_base_deletion.side_effect = RuntimeUpstreamError(
        404, b'{"code":"KNOWLEDGE_JOB_NOT_FOUND"}', {},
    )
    finished = asyncio.run(p.coordinator.resume_request('kb-one', pending['knowledge_id'], p.s.actor))
    assert finished['deletion_request']['phase'] == 'metadata_pending'
    original, recovered = p.client.delete_knowledge_base.await_args_list
    assert original == recovered


@pytest.mark.parametrize('resuming', [False, True])
def test_runtime_collection_conflict_records_a_block_without_finalizing(parent, resuming):
    p = parent
    if resuming:
        p.client.delete_knowledge_base.side_effect = RuntimeServiceTimeoutError('lost')
        asyncio.run(p.coordinator.request('kb-one', p.s.actor))
        p.client.inspect_knowledge_base_deletion.side_effect = RuntimeUpstreamError(
            404, b'{"code":"KNOWLEDGE_JOB_NOT_FOUND"}', {},
        )
    else:
        asyncio.run(p.coordinator.admit_request('kb-one', p.s.actor))

    p.client.delete_knowledge_base.side_effect = RuntimeUpstreamError(409, b'{}', {})
    asyncio.run(p.coordinator.resume_request('kb-one', 1, p.s.actor))

    row = p.s.records.get(KB, 1, context=context())
    assert row['delete_flag'] == 'N'
    assert row['deletion_request']['phase'] == 'collection_submitting'
    assert row['deletion_request']['block_reason'] == 'reconciliation'
    assert row['deletion_request']['next_attempt_at'] > 0


def test_denial_before_admission_propagates_without_recording_a_deletion(parent, mocker):
    before = parent.s.records.get(KB, 1, context=context())
    denied = RuntimeUpstreamError(403, b'{}', {})
    mocker.patch('management.services.knowledge_base.base_deletion.coordinator.request_knowledge_base_deletion',
                 side_effect=denied)

    with pytest.raises(RuntimeUpstreamError) as info:
        asyncio.run(parent.coordinator.request('kb-one', parent.s.actor))

    assert info.value is denied
    assert parent.s.records.get(KB, 1, context=context()) == before
    parent.client.delete_knowledge_base.assert_not_awaited()


def test_denied_collection_lookup_blocks_cleanup_without_resubmitting(parent):
    reserved, _ = parent.journal.begin_collection(parent.admit(), context=context())
    parent.client.inspect_knowledge_base_deletion.side_effect = RuntimeUpstreamError(403, b'{}', {})

    asyncio.run(parent.coordinator.resume_request('kb-one', reserved['knowledge_id'], parent.s.actor))

    row = parent.s.records.get(KB, 1, context=context())
    assert row['delete_flag'] == 'N'
    assert row['deletion_request']['phase'] == 'collection_submitting'
    assert row['deletion_request']['block_reason'] == 'authorization'
    assert row['deletion_request']['next_attempt_at'] > 0
    parent.client.inspect_knowledge_base_deletion.assert_awaited_once()
    parent.client.delete_knowledge_base.assert_not_awaited()


def test_collection_upstream_failure_is_not_mislabeled_as_conflict(parent):
    p = parent
    p.client.delete_knowledge_base.side_effect = RuntimeUpstreamError(502, b'{}', {})
    with pytest.raises(RuntimeUpstreamError) as info:
        asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert info.value.status_code == 502
    saved = p.s.records.get(KB, 1, context=context())['deletion_request']
    assert saved['phase'] == 'collection_submitting'
    assert saved.get('block_reason') is None


@pytest.mark.parametrize("source_unverified", [False, True])
def test_pending_file_prevents_collection_and_shares_parent_deadline(parent, source_unverified):
    p, s = parent, parent.s
    s.service.admit([s.spec(object_name=None, bucket_name=None)], context=context())
    s.records.patch(FILES, 'a' * 32, FieldPatch(set_values={'status': 'FAILED'}), expected=None, context=context())
    if source_unverified:
        p.files.request.side_effect = DeletionSourceUnverified()
    else:
        p.files.request.return_value = {'status': 'DELETE_REQUESTED', 'stage': 'DELETE_RUNTIME_PENDING'}
    outer = context()
    row = asyncio.run(p.coordinator.request('kb-one', s.actor, context=outer))
    assert row['deletion_request']['phase'] == 'files'
    args, kwargs = p.files.request.call_args
    assert args == ('kb-one', None, 'full', s.actor)
    assert kwargs['file_id'] == 'a' * 32 and kwargs['remove_tags'] is False
    assert kwargs['context'].deadline <= outer.deadline
    assert kwargs['context'].cancelled.is_set()
    p.client.delete_knowledge_base.assert_not_awaited()


@pytest.mark.parametrize('status,stage', [
    ('UPLOADED', 'INGEST_ACCEPTED'),
    ('PROCESSING', 'CLEANSE_PENDING'),
    ('FORWARDING', 'RUNTIME_SUBMITTING'),
])
def test_active_target_file_is_deleted_before_collection_and_other_kb_is_untouched(parent, status, stage):
    p, s = parent, parent.s
    s.service.admit([s.spec(object_name=None, bucket_name=None)], context=context())
    s.records.patch(FILES, 'a' * 32, FieldPatch(set_values={'status': status, 'stage': stage}),
                    expected=None, context=context())
    other_id = 'b' * 32
    with s.engine.begin() as connection:
        target = connection.execute(s.files.select()).mappings().one()
        connection.execute(s.files.insert(), {**target, 'file_id': other_id, 'knowledge_id': 2, 'index_name': 'kb-two'})
    foreign = s.records.get(FILES, other_id, context=context())
    assert foreign['status'] == status and foreign['stage'] == stage

    def finish_sync(**kwargs):
        intent = KnowledgeDeletionIntent(knowledge_id=1, file_id='a' * 32, file_version=0,
                                         user_id='user-a', scope='full', index_name='kb-one',
                                         filename='a' * 32 + '.txt', object_name=None, source=None)
        s.records.patch(FILES, 'a' * 32, FieldPatch(set_values={
            'status': 'DELETED', 'stage': 'DELETE_DONE', 'deleted_vector_count': 0,
            'deletion_request': intent.model_dump(mode='json'),
        }), expected=None, context=kwargs['context'])
        # SourceDeletion also updates the KB's last document time and advances its revision.
        s.records.patch(KB, 1, FieldPatch(set_values={}), expected=None, context=kwargs['context'])
        return s.records.get(FILES, 'a' * 32, context=kwargs['context'])

    async def finish(index, path, scope, actor, **kwargs):
        return await asyncio.to_thread(finish_sync, **kwargs)

    p.files.request.side_effect = finish
    result = asyncio.run(p.coordinator.request('kb-one', s.actor))
    assert result['deletion_request']['phase'] == 'metadata_pending'
    p.files.request.assert_awaited_once()
    assert p.files.request.call_args.kwargs['file_id'] == 'a' * 32
    assert s.records.get(FILES, other_id, context=context()) == foreign
    p.client.delete_knowledge_base.assert_awaited_once()


def test_unknown_rpc_is_inspected_later_without_resubmission(parent):
    p = parent
    p.client.delete_knowledge_base.side_effect = RuntimeServiceTimeoutError('slow')
    row = asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert row['deletion_request']['phase'] == 'collection_submitting'
    lookup = p.journal.lookup(row)
    p.client.inspect_knowledge_base_deletion.side_effect = RuntimeUpstreamError(404, b'missing', {})
    assert asyncio.run(p.coordinator.request('kb-one', p.s.actor))['deletion_request']['phase'] == 'collection_submitting'
    p.client.inspect_knowledge_base_deletion.side_effect = None
    p.client.inspect_knowledge_base_deletion.return_value = KnowledgeBaseDeleteState(
        **lookup.model_dump(), status='deleted', physical_cleanup_complete=True,
    )
    assert asyncio.run(p.coordinator.request('kb-one', p.s.actor))['deletion_request']['phase'] == 'metadata_pending'
    p.client.delete_knowledge_base.assert_awaited_once()
    assert p.client.inspect_knowledge_base_deletion.await_count == 2


def test_total_deadline_keeps_reserved_phase_and_closes_cancellation(parent):
    p = parent
    reserved, _ = p.journal.begin_collection(p.admit(), context=context())
    operation = context()
    operation = replace(operation, deadline=monotonic() + .2)

    async def stall(*args, **kwargs):
        await asyncio.sleep(1)

    p.client.inspect_knowledge_base_deletion.side_effect = stall
    row = asyncio.run(p.coordinator.request('kb-one', p.s.actor, context=operation))
    assert row == reserved
    p.client.delete_knowledge_base.assert_not_awaited()
    p.client.inspect_knowledge_base_deletion.assert_awaited_once()


def test_unexpected_rpc_error_propagates_with_reserved_state(parent):
    p = parent
    p.client.delete_knowledge_base.side_effect = ValueError('invalid reply')
    with pytest.raises(ValueError, match='invalid reply'):
        asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    row = p.s.records.get(KB, 1, context=context())
    assert row['deletion_request']['phase'] == 'collection_submitting'


def test_stale_revision_never_changes_reserved_phase(parent):
    p = parent
    row = p.admit()
    p.s.records.patch(KB, 1, FieldPatch(set_values={}), expected=Revision(str(row['version'])), context=context())
    with pytest.raises(Conflict):
        p.journal.begin_collection(row, context=context())
    assert p.s.records.get(KB, 1, context=context())['deletion_request']['phase'] == 'files'


def test_different_current_editor_only_acknowledges_original_intent(parent):
    p = parent
    row = p.admit()
    original = {**row['deletion_request'], 'user_id': 'original-editor'}
    p.s.records.patch(KB, 1, FieldPatch(set_values={'deletion_request': original}), expected=None, context=context())
    result = asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert result['deletion_request'] == original
    p.client.delete_knowledge_base.assert_not_awaited()
    p.client.inspect_knowledge_base_deletion.assert_not_awaited()
    p.files.request.assert_not_awaited()
    with pytest.raises(ScopeDenied):
        p.journal.begin_collection(result, context=context())


def test_lost_reservation_receipt_is_not_followed_by_delete(parent, monkeypatch):
    p = parent
    p.admit()
    patch = type(p.s.records).patch

    def lose(self, dataset, key, fields, **kwargs):
        result = patch(self, dataset, key, fields, **kwargs)
        if dataset == KB:
            return WriteReceipt(result.operation_id, matched=False, outcome=WriteOutcome.UNKNOWN)
        return result

    with monkeypatch.context() as local:
        local.setattr(type(p.s.records), 'patch', lose)
        result = asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert result['deletion_request']['phase'] == 'files'
    # An unknown transaction is rolled back by this controlled fault; neither outcome allows replay here.
    p.client.delete_knowledge_base.assert_not_awaited()


def test_every_page_is_considered_before_collection_reservation(parent, monkeypatch):
    p = parent
    pages = []

    def page(row, actor, operation, cursor):
        pages.append(cursor)
        if cursor is None:
            return Page(({'file_id': 'b' * 32, 'status': 'DELETED', 'stage': 'DELETE_DONE'},), 'next')
        return Page(({'file_id': 'c' * 32, 'status': 'COMPLETED', 'stage': 'SOURCE_DELETED'},))

    monkeypatch.setattr(p.coordinator, '_page', page)
    p.files.request.return_value = {'status': 'DELETE_REQUESTED', 'stage': 'DELETE_ACCEPTED'}
    row = asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert pages == [None, 'next']
    assert row['deletion_request']['phase'] == 'files'
    assert p.files.request.call_args.kwargs['file_id'] == 'c' * 32
    assert p.files.request.call_args.args[2] == 'full'
    p.client.delete_knowledge_base.assert_not_awaited()


@pytest.mark.parametrize('error', [ScopeDenied(), DeletionSourceUnverified()])
def test_file_cleanup_failure_leaves_base_pending_and_advances_next_file(parent, monkeypatch, caplog, error):
    p = parent
    rows = tuple({'file_id': char * 32, 'status': 'FORWARDING', 'stage': 'RUNTIME_SUBMITTING'}
                 for char in ('a', 'b'))
    monkeypatch.setattr(p.coordinator, '_page', lambda *args: Page(rows))
    p.files.request.side_effect = [error, {'status': 'DELETED', 'stage': 'DELETE_DONE'}]

    row = asyncio.run(p.coordinator.request('kb-one', p.s.actor))

    assert row['deletion_request']['phase'] == 'files'
    saved = p.s.records.get(KB, 1, context=context())['deletion_request']
    assert saved['block_reason'] == ('authorization' if isinstance(error, ScopeDenied) else 'file_cleanup')
    assert saved['next_attempt_at'] > 0
    assert [call.kwargs['file_id'] for call in p.files.request.await_args_list] == ['a' * 32, 'b' * 32]
    assert 'knowledge_base_file_cleanup_blocked' in caplog.text
    p.client.delete_knowledge_base.assert_not_awaited()


@pytest.mark.parametrize(('stage', 'error', 'reason'), [
    ('SOURCE_UPLOAD', None, None),
    ('SOURCE_UPLOAD', 'SOURCE_UPLOAD_PENDING', 'reconciliation'),
    ('SOURCE_REVIEW', 'SOURCE_IDENTITY_MISMATCH', 'reconciliation'),
])
def test_unconfirmed_upload_waits_for_its_publisher(parent, monkeypatch, stage, error, reason):
    p = parent
    file = {'file_id': 'a' * 32, 'status': 'UPLOADING', 'stage': stage, 'error_code': error,
            'deletion_request': {'scope': 'full'}}
    monkeypatch.setattr(p.coordinator, '_page', lambda *args: Page((file,)))
    p.files.request.return_value = file
    asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    saved = p.s.records.get(KB, 1, context=context())['deletion_request']
    assert saved['phase'] == 'files'
    assert saved.get('block_reason') == reason
    if reason:
        assert saved['next_attempt_at'] > 0
    p.client.delete_knowledge_base.assert_not_awaited()


def test_source_still_present_blocks_base_for_reconciliation(parent, monkeypatch):
    p = parent
    file = {
        "file_id": "a" * 32, "status": "DELETE_REQUESTED", "stage": "DELETE_SOURCE_DELETING",
        "deletion_request": {"scope": "full"},
    }
    monkeypatch.setattr(p.coordinator, "_page", lambda *args: Page((file,)))
    p.files.request.return_value = file
    asyncio.run(p.coordinator.request("kb-one", p.s.actor))
    saved = p.s.records.get(KB, 1, context=context())["deletion_request"]
    assert saved["phase"] == "files"
    assert saved["block_reason"] == "reconciliation"
    assert saved["next_attempt_at"] > 0
    p.client.delete_knowledge_base.assert_not_awaited()


def test_inflight_source_only_delete_keeps_its_owner_while_other_files_advance(parent, monkeypatch):
    p = parent
    other_file = 'b' * 32
    source_file = 'a' * 32
    rows = (
        {'file_id': source_file, 'status': 'COMPLETED', 'stage': 'DELETE_SOURCE_DELETING',
         'deletion_request': {'scope': 'source_only'}},
        {'file_id': other_file, 'status': 'FORWARDING', 'stage': 'RUNTIME_SUBMITTING', 'deletion_request': None},
    )
    monkeypatch.setattr(p.coordinator, '_page', lambda *args: Page(rows))
    p.files.request.return_value = {'status': 'DELETED', 'stage': 'DELETE_DONE'}

    row = asyncio.run(p.coordinator.request('kb-one', p.s.actor))

    assert row['deletion_request']['phase'] == 'files'
    p.files.request.assert_awaited_once()
    assert p.files.request.call_args.kwargs['file_id'] == other_file
    p.client.delete_knowledge_base.assert_not_awaited()


def test_caller_cancellation_preserves_reserved_phase_and_cancels_rpc(parent):
    p = parent
    reserved, _ = p.journal.begin_collection(p.admit(), context=context())
    seen = []

    async def cancel_rpc(*args, **kwargs):
        seen.append(True)
        raise asyncio.CancelledError()

    p.client.inspect_knowledge_base_deletion.side_effect = cancel_rpc
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(p.coordinator.request('kb-one', p.s.actor))
    assert seen == [True]
    assert p.s.records.get(KB, 1, context=context()) == reserved
    p.client.delete_knowledge_base.assert_not_awaited()


def test_expired_context_prevents_late_terminal_commit(parent):
    p = parent
    reserved, payload = p.journal.begin_collection(p.admit(), context=context())
    expired = replace(context(), deadline=monotonic() - 1)
    from nexent.storage.errors import DeadlineExceeded

    with pytest.raises(DeadlineExceeded):
        p.journal.observe_collection(reserved, p.completed(payload), context=expired)
    assert p.s.records.get(KB, 1, context=context()) == reserved
