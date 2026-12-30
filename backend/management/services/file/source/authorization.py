# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind managed source objects to live knowledge permissions before file I/O."""

import logging
from collections import defaultdict
from time import monotonic
from uuid import uuid4

from infrastructure.rdb.storage_ledger import LEDGER
from infrastructure.storage.files.ledger import ledger_record_ports
from nexent.core.concurrency import run_blocking
from nexent.storage.errors import DeadlineExceeded, OperationCancelled, ScopeDenied
from nexent.storage.models import Comparison, Junction, OperationContext, PageRequest, RecordQuery

from agentos.identity import ServicePrincipal
from contracts.constants import environment
from contracts.file.tickets import SourceBinding
from management.services.knowledge_base.file.reader import KnowledgeBaseNotFound, KnowledgeFileReader


logger = logging.getLogger(__name__)


def require_actor_scope(records, actor):
    scope = records.scope
    if (scope.service_role != "management" or scope.system or scope.resource_prefix
            or scope.actor_id != actor.user_id or scope.tenant_id != actor.tenant_id):
        raise ScopeDenied()


def _committed_sources(records, bucket, keys, context):
    """Never select an arbitrary match for a missing or ambiguous object."""
    for start in range(0, len(keys), 100):
        batch = keys[start:start + 100]
        query = RecordQuery(where=Junction("and", (
            Comparison("bucket_name", "eq", bucket),
            Comparison("object_name", "in", batch),
            Comparison("status", "eq", "COMMITTED"),
        )))
        page = records.query(LEDGER, query, PageRequest(limit=len(batch) + 1), context=context)
        if page.next_cursor:
            raise ScopeDenied()
        matches = defaultdict(list)
        for row in page.items:
            matches[row["object_name"]].append(row)
        for key in batch:
            if len(matches[key]) == 1:
                yield matches[key][0]


def authorize_sources(keys, bucket, actor, *, edit, context, reader, ledger_ports):
    """Return only allowed records. A denied KB cannot suppress other authorized items."""
    with ledger_ports(actor.tenant_id, actor.user_id, context=context) as records:
        require_actor_scope(records, actor)
        rows = list(_committed_sources(records, bucket, list(dict.fromkeys(keys)), context))

    allowed = {}
    knowledges = {}
    for row in rows:
        if row["tenant_id"] != actor.tenant_id or not row["index_name"] or not row["knowledge_id"]:
            continue
        index = row["index_name"]
        if index not in knowledges:
            try:
                knowledges[index] = reader.knowledge(index, actor, edit=edit, context=context)
            except (ScopeDenied, KnowledgeBaseNotFound):
                knowledges[index] = None
        kb = knowledges[index]
        if not kb or (not edit and kb.get("deletion_request") is not None):
            continue
        if all(kb[field] == row[field] for field in ("tenant_id", "knowledge_id", "index_name")):
            allowed[row["object_name"]] = row
    return allowed


def _source_read_bindings(keys, actor):
    context = OperationContext("source-read-" + uuid4().hex, monotonic() + 10)
    try:
        rows = authorize_sources(
            keys, environment.MINIO_DEFAULT_BUCKET, actor, edit=False, context=context,
            reader=KnowledgeFileReader(), ledger_ports=ledger_record_ports,
        )
        return {
            key: (actor.user_id, actor.tenant_id, row["knowledge_id"], row["storage_object_id"])
            for key, row in rows.items()
        }
    except (DeadlineExceeded, OperationCancelled):
        raise
    except Exception as error:
        logger.warning("Source authorization failed operation_id=%s reason=%s",
                       context.operation_id, type(error).__name__)
        return {}


async def source_read_bindings(keys, user_id, tenant_id) -> dict[str, SourceBinding]:
    if not keys or not user_id or not tenant_id or not environment.MINIO_DEFAULT_BUCKET:
        return {}
    return await run_blocking(
        "knowledge-source-read", _source_read_bindings, keys, ServicePrincipal(user_id, tenant_id),
        lane="data-process", owner="management.file",
    )
