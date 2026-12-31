# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D1: the persistent deletion journal fences document deletion without Redis."""

from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from agentos.knowledge.protocol import KnowledgeJobState, ObjectReference
from contracts.knowledge.deletion import DELETION_DATASET, KnowledgeDeletionIntent
from infrastructure.rdb import knowledge_deletion as deletion_rdb
from infrastructure.rdb.knowledge_deletion import bind_deletion_records
from infrastructure.rdb.knowledge_file_record import KnowledgeFileLifecycle
from management.services.knowledge_base.deletion.journal import DeletionJournal
from nexent.storage.errors import Conflict, OutcomeUnknown, ScopeDenied
from nexent.storage.models import (
    OperationContext,
    StorageScope,
    WriteOutcome,
    WriteReceipt,
)

CASE_ID = 'UT-BE-AUTO-BB2EEA5C837979B4'
TENANT = 'tenant-a'
USER = 'user-a'
FILE_ID = 'a' * 32
INDEX_NAME = 'kb-delete-fence-proof'
OBJECT_NAME = 'knowledge_base/kb-delete-fence-proof/report.pdf'
SOURCE_SHA256 = 'b' * 64

pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage('D1')]


def context():
    return OperationContext('kb-delete-fence-' + uuid4().hex, monotonic() + 10)


def intent(**changes):
    values = {
        'knowledge_id': 1, 'file_id': FILE_ID, 'file_version': 0, 'user_id': USER,
        'scope': 'full', 'index_name': INDEX_NAME, 'filename': 'report.pdf',
        'object_name': OBJECT_NAME,
        'source': ObjectReference(space='files', key=OBJECT_NAME, version='version:1', sha256=SOURCE_SHA256),
    }
    values.update(changes)
    return KnowledgeDeletionIntent(**values)


@pytest.fixture
def store(monkeypatch):
    original = deletion_rdb.files
    table = sa.Table('deletion_files', sa.MetaData(), *[
        sa.Column(
            column.name,
            sa.JSON(none_as_null=True) if isinstance(column.type, sa.JSON) else column.type,
            primary_key=column.primary_key,
            nullable=column.nullable,
        )
        for column in original.c
    ])
    engine = sa.create_engine('sqlite://')
    table.create(engine)
    monkeypatch.setattr(deletion_rdb, 'files', table)
    with engine.begin() as connection:
        connection.execute(table.insert().values(
            file_id=FILE_ID, tenant_id=TENANT, knowledge_id=1, index_name=INDEX_NAME,
            original_filename='report.pdf', object_name=OBJECT_NAME, source_generation=0,
            source_space='files', source_key=OBJECT_NAME, source_revision='version:1',
            source_sha256=SOURCE_SHA256, status='COMPLETED', stage='COMPLETE',
            processing_attempt=0, version=3, delete_flag='N',
        ))
    records = bind_deletion_records(
        StorageScope('management', TENANT, USER, frozenset({DELETION_DATASET})), engine,
    )
    journal = DeletionJournal(records)
    try:
        yield SimpleNamespace(
            engine=engine, table=table, records=records, journal=journal,
            row=lambda: journal.record(FILE_ID, context=context()),
        )
    finally:
        records.close()
        engine.dispose()


def test_admission_persists_the_fence_and_accepts_only_the_same_intent(store):
    original = store.row()
    admitted = store.journal.admit(intent(), original, context=context())
    assert (admitted['status'], admitted['stage'], admitted['version']) == (
        'DELETE_REQUESTED', 'DELETE_ACCEPTED', 4,
    )
    assert admitted['deletion_request'] == intent().model_dump(mode='json')
    assert admitted['deleted_vector_count'] is None

    # A fresh journal reads the durable fence: it is not process-local, expiring state.
    assert DeletionJournal(store.records).request(admitted) == intent()
    assert DeletionJournal(store.records).admit(intent(), admitted, context=context()) == admitted

    with pytest.raises(Conflict):
        store.journal.admit(intent(filename='other.pdf'), admitted, context=context())
    with pytest.raises(Conflict):
        store.journal.admit(intent(), original, context=context())
    assert store.journal.request(store.row()) == intent()


def test_fence_is_scoped_to_the_owner_and_tenant(store):
    admitted = store.journal.admit(intent(), store.row(), context=context())
    foreign_user = bind_deletion_records(
        StorageScope('management', TENANT, 'user-b', frozenset({DELETION_DATASET})), store.engine,
    )
    foreign_tenant = bind_deletion_records(
        StorageScope('management', 'tenant-b', USER, frozenset({DELETION_DATASET})), store.engine,
    )
    try:
        with pytest.raises(ScopeDenied):
            DeletionJournal(foreign_user).request(admitted)
        assert foreign_tenant.get(DELETION_DATASET, FILE_ID, context=context()) is None
    finally:
        foreign_user.close()
        foreign_tenant.close()


def test_unknown_write_is_not_replayed_and_leaves_no_false_success(store):
    original = store.row()
    original_patch = store.records.patch
    calls = []

    def unknown_patch(*args, **kwargs):
        calls.append((args, kwargs))
        return WriteReceipt('unknown', False, outcome=WriteOutcome.UNKNOWN)

    store.records.patch = unknown_patch
    try:
        with pytest.raises(OutcomeUnknown):
            store.journal.admit(intent(), original, context=context())
        assert len(calls) == 1
    finally:
        store.records.patch = original_patch
    assert store.row()['deletion_request'] is None


def test_confirmed_write_with_unreadable_result_keeps_the_fence(store, monkeypatch):
    original = store.row()
    original_get = store.records.get
    monkeypatch.setattr(store.records, 'get', lambda *args, **kwargs: None)
    with pytest.raises(OutcomeUnknown):
        store.journal.admit(intent(), original, context=context())
    monkeypatch.setattr(store.records, 'get', original_get)

    fenced = store.row()
    assert (fenced['status'], fenced['stage']) == ('DELETE_REQUESTED', 'DELETE_ACCEPTED')
    assert fenced['deletion_request'] == intent().model_dump(mode='json')
    assert store.journal.admit(intent(), fenced, context=context()) == fenced


def test_fence_clears_only_after_confirmed_physical_deletion(store):
    admitted = store.journal.admit(intent(), store.row(), context=context())
    pending, request = store.journal.begin_runtime(admitted, context=context())
    assert request == intent().runtime_request()
    assert pending['stage'] == 'DELETE_RUNTIME_SUBMITTING'

    cleanup = KnowledgeJobState(**intent().runtime_lookup(TENANT).model_dump(), status='cleanup_pending')
    observed = store.journal.observe_runtime(pending, cleanup, context=context())
    assert observed['stage'] == 'DELETE_RUNTIME_PENDING'
    deleted = cleanup.model_copy(update={
        'status': 'deleted', 'physical_cleanup_complete': True,
        'processed_chunks': 2, 'total_chunks': 2,
    })
    cleansed = store.journal.observe_runtime(observed, deleted, context=context())
    assert cleansed['stage'] == 'DELETE_CLEANSE_PENDING'
    assert cleansed['deleted_vector_count'] == 2

    with pytest.raises(Conflict):
        store.journal.confirm_cleanse_drained(cleansed, physical_completion_confirmed=False, context=context())
    ready = store.journal.confirm_cleanse_drained(cleansed, physical_completion_confirmed=True, context=context())
    deleting = store.journal.begin_source(ready, context=context())
    assert deleting['stage'] == 'DELETE_SOURCE_DELETING'
    with pytest.raises(Conflict):
        store.journal.finish_source(deleting, physical_absence_confirmed=False, context=context())
    assert store.row()['stage'] == 'DELETE_SOURCE_DELETING'

    final = store.journal.finish_source(deleting, physical_absence_confirmed=True, context=context())
    assert (final['status'], final['stage']) == ('DELETED', 'DELETE_DONE')
    assert final['deleted_at']
    assert store.journal.admit(intent(), final, context=context()) == final
    with pytest.raises(Conflict):
        store.journal.begin_source(final, context=context())
