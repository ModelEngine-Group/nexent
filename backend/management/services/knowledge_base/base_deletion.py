# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Fence new KB work before advancing its existing file and collection cleanup."""

from time import time

from contracts.knowledge_admission import KNOWLEDGE_ADMISSION_DATASET as KB
from contracts.knowledge_admission import (
    KnowledgeBaseDeletionIntent,
    KnowledgeOwnerCleanup,
)
from contracts.knowledge_base_deletion import (
    KnowledgeBaseDeleteAuthorization,
    KnowledgeBaseDeleteLookup,
    KnowledgeBaseDeleteState,
    knowledge_base_deletion_id,
    runtime_base_delete_request,
)
from management.services.knowledge_base.admission import (
    change_knowledge_admission,
    require_admission_actor,
)
from management.services.knowledge_base.file_authorization import (
    KnowledgeFileAuthorization,
)
from management.services.knowledge_base.owner_cleanup import (
    authorize_owner_cleanup_admission,
    authorize_tenant_cleanup_admission,
    has_cleanup_authority,
    require_private_owner,
    require_tenant_resource,
)
from nexent.storage.errors import Conflict, ScopeDenied
from nexent.storage.models import Revision


BLOCKED_DELETION_RETRY_SECONDS = 15


class KnowledgeBaseDeletionJournal:
    """Persist the parent phase before its single collection deletion request."""

    def __init__(self, records, resources, actor):
        require_admission_actor(records, resources, actor)
        self.records, self.resources, self.actor = records, resources, actor

    def load(self, knowledge_id, *, context):
        require_admission_actor(self.records, self.resources, self.actor)
        knowledge = KnowledgeFileAuthorization(self.resources, user_id=self.actor.user_id).resolve_knowledge(
            knowledge_id, edit=True, cleanup=True, context=context,
        )
        row = self.records.get(KB, knowledge_id, context=context)
        if row is None or row['index_name'] != knowledge['index_name'] or row['tenant_id'] != self.actor.tenant_id:
            raise ScopeDenied()
        self.intent(row)
        return row

    def intent(self, row):
        intent = KnowledgeBaseDeletionIntent.model_validate(row['deletion_request'])
        if (intent.user_id != self.actor.user_id or row['tenant_id'] != self.actor.tenant_id):
            raise ScopeDenied()
        if intent.knowledge_id != row['knowledge_id'] or intent.index_name != row['index_name']:
            raise Conflict()
        return intent

    def payload(self, row):
        intent = self.intent(row)
        return runtime_base_delete_request(intent.knowledge_id)

    def lookup(self, row, *, context=None):
        if context is not None:
            current = self.load(row['knowledge_id'], context=context)
            if current['version'] != row['version']:
                raise Conflict()
        payload = self.payload(row)
        return KnowledgeBaseDeleteLookup(knowledge_id=payload.knowledge_id, job_id=knowledge_base_deletion_id(
            payload, self.actor.tenant_id, self.actor.user_id,
        ))

    def _change(self, transaction, previous, phase, *, context):
        knowledge = KnowledgeFileAuthorization(self.resources, user_id=self.actor.user_id).resolve_knowledge(
            previous['knowledge_id'], edit=True, cleanup=True, context=context,
        )
        current = transaction.get(KB, previous['knowledge_id'], context=context)
        if current is None or current['version'] != previous['version'] or current['index_name'] != knowledge['index_name']:
            raise Conflict()
        intent = self.intent(current).model_copy(update={'phase': phase, 'block_reason': None, 'next_attempt_at': None})
        return change_knowledge_admission(transaction, previous, {'deletion_request': intent.storage_snapshot()},
                                           expected=Revision(str(previous['version'])), context=context)

    def set_block_reason(self, knowledge_id, index_name, reason, *, context):
        # This writes status only. Even a revoked original actor cannot advance a cleanup here.
        with self.records.transaction(context=context) as transaction:
            row = transaction.get(KB, knowledge_id, context=context)
            if row is None or row['index_name'] != index_name or row['delete_flag'] != 'N':
                return
            intent = self.intent(row)
            now = int(time())
            if intent.phase == 'deleted' or (intent.block_reason == reason and (
                reason is None or (intent.next_attempt_at or 0) > now
            )):
                return
            updated = intent.model_copy(update={
                'block_reason': reason,
                'next_attempt_at': now + BLOCKED_DELETION_RETRY_SECONDS if reason is not None else None,
            })
            return change_knowledge_admission(transaction, row, {'deletion_request': updated.storage_snapshot()},
                                              expected=Revision(str(row['version'])), context=context)

    def begin_collection(self, row, *, context):
        from management.services.knowledge_base.base_deletion_authorization import (
            authorize_base_deletion,
        )

        if self.intent(row).phase != 'files':
            raise Conflict()
        with self.records.transaction(context=context) as transaction:
            authorize_base_deletion(transaction, self.resources,
                                    KnowledgeBaseDeleteAuthorization(knowledge_id=row['knowledge_id']),
                                    self.actor, context=context)
            reserved = self._change(transaction, row, 'collection_submitting', context=context)
        return reserved, self.payload(reserved)

    def observe_collection(self, row, state, *, context):
        if self.intent(row).phase != 'collection_submitting':
            raise Conflict()
        if not isinstance(state, KnowledgeBaseDeleteState) or any(
            getattr(state, field) != getattr(self.lookup(row), field) for field in ('knowledge_id', 'job_id')
        ):
            raise ScopeDenied()
        # Always check live DAC, including when the remote task is still pending.
        current = self.load(row['knowledge_id'], context=context)
        if current['version'] != row['version']:
            raise Conflict()
        if state.status != 'deleted' or state.physical_cleanup_complete is not True:
            return current
        with self.records.transaction(context=context) as transaction:
            return self._change(transaction, row, 'metadata_pending', context=context)


def request_knowledge_base_deletion(records, resources, index_name, actor, *, context):
    return _request(records, resources, index_name, actor, owner_user_id=None, purpose=None, context=context)


def request_knowledge_base_owner_deletion(records, resources, index_name, owner_user_id, purpose, actor, *, context):
    return _request(records, resources, index_name, actor, owner_user_id=owner_user_id, purpose=purpose, context=context)


def request_knowledge_base_tenant_deletion(records, resources, index_name, actor, *, context):
    return _request(records, resources, index_name, actor, owner_user_id=None, purpose=None,
                    tenant_cleanup=True, context=context)


def _existing_scope(row, owner_user_id, purpose, actor, tenant_cleanup):
    if not has_cleanup_authority(row, actor.user_id, actor.tenant_id):
        return None
    intent = KnowledgeBaseDeletionIntent.model_validate(row['deletion_request'])
    if tenant_cleanup and intent.tenant_cleanup is not None:
        return intent.tenant_cleanup
    scope = intent.owner_cleanup
    if (not tenant_cleanup and scope is not None and scope.owner_user_id == owner_user_id
            and scope.purpose == purpose):
        return scope
    raise ScopeDenied()


def _require_cleanup_resource(row, cleanup, actor):
    if isinstance(cleanup, KnowledgeOwnerCleanup):
        require_private_owner(row, cleanup.owner_user_id, actor.tenant_id)
    else:
        require_tenant_resource(row, actor.tenant_id)


def _request(records, resources, index_name, actor, *, owner_user_id, purpose, context, tenant_cleanup=False):
    require_admission_actor(records, resources, actor)
    authorization = KnowledgeFileAuthorization(resources, user_id=actor.user_id)
    knowledge = authorization._one('cleanse_knowledge', 'index_name', index_name, context)
    previous = records.get(KB, knowledge['knowledge_id'], context=context)
    if previous is None or previous['index_name'] != index_name:
        raise ScopeDenied()
    cleanup = _existing_scope(previous, owner_user_id, purpose, actor, tenant_cleanup)
    if cleanup is None:
        if tenant_cleanup:
            cleanup = authorize_tenant_cleanup_admission(previous, actor, context=context)
        elif owner_user_id is None:
            authorization.resolve_knowledge(knowledge['knowledge_id'], edit=True, cleanup=True, context=context)
        else:
            cleanup = authorize_owner_cleanup_admission(previous, owner_user_id, purpose, actor, context=context)
    with records.transaction(context=context) as transaction:
        row = transaction.get(KB, knowledge['knowledge_id'], context=context)
        if row is None or row['index_name'] != index_name:
            raise ScopeDenied()
        if row['deletion_request'] is not None:
            original = KnowledgeBaseDeletionIntent.model_validate(row['deletion_request'])
            if original.knowledge_id != row['knowledge_id'] or original.index_name != index_name:
                raise Conflict()
            existing = _existing_scope(row, owner_user_id, purpose, actor, tenant_cleanup)
            if existing is not None or cleanup is None:
                return row
            if original.user_id != actor.user_id:
                raise Conflict()
            intent = original.model_copy(update={
                'owner_cleanup': cleanup if isinstance(cleanup, KnowledgeOwnerCleanup) else None,
                'tenant_cleanup': cleanup if tenant_cleanup else None,
            })
        else:
            intent = KnowledgeBaseDeletionIntent(knowledge_id=row['knowledge_id'], index_name=index_name,
                                                  user_id=actor.user_id,
                                                  owner_cleanup=cleanup if isinstance(cleanup, KnowledgeOwnerCleanup) else None,
                                                  tenant_cleanup=cleanup if tenant_cleanup else None)
        if cleanup is not None:
            _require_cleanup_resource(row, cleanup, actor)
        reserved = change_knowledge_admission(transaction, row, {'deletion_request': intent.storage_snapshot()},
                                               expected=Revision(str(row['version'])), context=context)
        if cleanup is not None:
            _require_cleanup_resource(reserved, cleanup, actor)
        return reserved
