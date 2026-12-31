# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Fence a single collection removal after all Runtime file writers have ended."""

from agentos.knowledge.deletion import (
    BASE_DELETION_DATASET as BASE,
)
from agentos.knowledge.deletion import (
    RUNTIME_FILES as FILES,
)
from agentos.knowledge.deletion import (
    RUNTIME_JOBS as JOBS,
)
from agentos.knowledge.deletion import (
    KnowledgeBaseDeleteLookup,
    KnowledgeBaseDeleteState,
    knowledge_base_deletion_id,
    runtime_base_delete_request,
)
from agentos.knowledge.mutation import STATES
from nexent.storage.errors import Conflict, NotFound, OutcomeUnknown, ScopeDenied
from nexent.storage.models import (
    Comparison,
    FieldPatch,
    Junction,
    PageRequest,
    RecordQuery,
    Revision,
    Sort,
    WriteOutcome,
)
from runtime.knowledge_base.chunk.journal import (
    ChunkMutationJournal,
    assert_knowledge_open,
)
from runtime.knowledge_base.collection.journal import KnowledgeCollectionJournal
from runtime.knowledge_base.jobs import KnowledgeJobNotFound


class KnowledgeBaseDeletionJournal:
    def __init__(self, records, actor, grant):
        if (records.scope.system or records.scope.service_role != 'runtime'
                or records.scope.actor_id != actor.user_id or records.scope.tenant_id != actor.tenant_id):
            raise ScopeDenied()
        self.records, self.actor, self.grant = records, actor, grant

    def ready(self, records, *, context):
        ChunkMutationJournal(records, self.grant.knowledge_id).assert_drained(context=context)
        unended = records.query(JOBS, RecordQuery(where=Junction('and', (
            Comparison('knowledge_id', 'eq', self.grant.knowledge_id), Comparison('writer_ended', 'eq', False),
        ))), PageRequest(limit=1), context=context)
        if unended.items:
            raise Conflict()
        cursor = None
        while True:
            page = records.query(FILES, RecordQuery(where=Comparison('knowledge_id', 'eq', self.grant.knowledge_id),
                                                     order_by=(Sort('record_id'),)), PageRequest(limit=200, cursor=cursor), context=context)
            if any(row['tombstone_version'] < row['latest_version'] or any(row[name] is not None for name in (
                'active_job_id', 'visible_job_id', 'visible_version', 'visible_generation',
            )) for row in page.items):
                raise Conflict()
            if page.next_cursor is None:
                return
            cursor = page.next_cursor

    def _identity(self, row, lookup):
        if row is None:
            raise NotFound()
        if (row['tenant_id'] != self.actor.tenant_id or row['user_id'] != self.actor.user_id
                or row['knowledge_id'] != lookup.knowledge_id or lookup.knowledge_id != self.grant.knowledge_id):
            raise ScopeDenied()
        if row['collection'] != self.grant.collection:
            raise Conflict()
        return row

    def record(self, lookup, *, context):
        row = self.records.get(BASE, lookup.job_id, context=context)
        if row is None:
            request = runtime_base_delete_request(lookup.knowledge_id)
            if lookup.job_id == knowledge_base_deletion_id(request, self.actor.tenant_id, self.actor.user_id):
                raise KnowledgeJobNotFound()
        return self._identity(row, lookup)

    def _confirmed_setup(self, verify_setup, context):
        setup = KnowledgeCollectionJournal(self.records, self.grant.knowledge_id).inspect(context=context)
        if setup is None:
            return None
        if (setup.phase != 'unknown' or not setup.writer_ended or setup.operation != 'ensure'
                or not setup.native_documents or setup.actor_id != self.actor.user_id or verify_setup is None):
            raise Conflict()
        if verify_setup(self.actor, self.grant, setup.dimensions, context=context) is not True:
            raise Conflict()
        return setup

    def reserve(self, request, *, context, verify_setup=None):
        if request.knowledge_id != self.grant.knowledge_id:
            raise ScopeDenied()
        lookup = KnowledgeBaseDeleteLookup(knowledge_id=request.knowledge_id,
                                           job_id=knowledge_base_deletion_id(request, self.actor.tenant_id, self.actor.user_id))
        existing = self.records.get(BASE, lookup.job_id, context=context)
        if existing is not None:
            return self._identity(existing, lookup), False
        # Observe the provider outside the transaction. A failed verification never releases a writer.
        setup = self._confirmed_setup(verify_setup, context)
        with self.records.transaction(context=context) as tx:
            chunks = ChunkMutationJournal(tx, self.grant.knowledge_id)
            state = chunks._locked_state(tx, context)
            existing = tx.get(BASE, lookup.job_id, context=context)
            if existing is not None:
                return self._identity(existing, lookup), False
            if setup is not None:
                # Replace this exact setup with the deletion fence atomically, including all writer checks.
                if state['active_count'] or KnowledgeCollectionJournal._setup(state) != setup:
                    raise Conflict()
                chunks._patch(tx, STATES, state, FieldPatch(
                    set_values={'collection_setup': None}, increments={'epoch': 1},
                ), context)
            assert_knowledge_open(tx, request.knowledge_id, context=context)
            self.ready(tx, context=context)
            row = tx.create(BASE, {'job_id': lookup.job_id, 'knowledge_id': request.knowledge_id,
                                  'user_id': self.actor.user_id, 'collection': self.grant.collection,
                                  'status': 'deleting'}, context=context)
        return row, True

    @staticmethod
    def state(row):
        return KnowledgeBaseDeleteState(knowledge_id=row['knowledge_id'], job_id=row['job_id'],
                                        status='deleted' if row['status'] == 'deleted' else 'cleanup_pending',
                                        physical_cleanup_complete=row['status'] == 'deleted')

    def finish(self, row, *, physical_absence_confirmed, context):
        if physical_absence_confirmed is not True:
            raise Conflict()
        with self.records.transaction(context=context) as tx:
            ChunkMutationJournal(tx, self.grant.knowledge_id)._locked_state(tx, context)
            lookup = KnowledgeBaseDeleteLookup(knowledge_id=row['knowledge_id'], job_id=row['job_id'])
            current = self._identity(tx.get(BASE, row['job_id'], context=context), lookup)
            self.ready(tx, context=context)
            if current['status'] == 'deleted':
                return self.state(current)
            receipt = tx.patch(BASE, row['job_id'], FieldPatch(set_values={'status': 'deleted'}),
                               expected=Revision(str(row['revision'])), context=context)
            if receipt.outcome is not WriteOutcome.CONFIRMED:
                raise OutcomeUnknown(operation_id=context.operation_id)
            if not receipt.matched:
                raise Conflict()
        return self.state({**row, 'status': 'deleted'})
