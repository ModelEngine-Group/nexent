# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


from collections import Counter, defaultdict
from time import monotonic
from typing import Dict, List, Optional
from uuid import uuid4

from infrastructure.object_storage.read_access import can_read_object
from infrastructure.storage.knowledge.catalog import CATALOG
from infrastructure.storage.knowledge.cleanse import knowledge_resource_ports
from infrastructure.storage.knowledge.document_quota import document_quota_ports
from nexent.core.concurrency import run_blocking
from nexent.storage.errors import ScopeDenied, Unavailable
from nexent.storage.models import Comparison, Junction, OperationContext, PageRequest, RecordQuery

from agentos.identity import ServicePrincipal
from contracts.constants import environment
from contracts.constants.constants import ASSET_OWNER_ATTACHMENTS_PREFIX
from contracts.file.tickets import SourceBinding, is_knowledge_source
from contracts.knowledge.scope import STORAGE_LEDGER_DATASET
from management.services.knowledge_base.file.authorization import KnowledgeFileAuthorization


def _knowledge_sources(ledger, names, tenant_id, context):
    """Map exact object names to their owning KB IDs and committed ticket identities."""
    if not environment.MINIO_DEFAULT_BUCKET:
        raise Unavailable()
    sources = {}
    for start in range(0, len(names), 100):
        batch = names[start:start + 100]
        query = RecordQuery(where=Junction("and", (
            Comparison("bucket_name", "eq", environment.MINIO_DEFAULT_BUCKET),
            Comparison("object_name", "in", batch),
            Comparison("status", "eq", "COMMITTED"),
        )))
        page = ledger.query(STORAGE_LEDGER_DATASET, query, PageRequest(limit=len(batch) + 1), context=context)
        if page.next_cursor:
            continue
        counts = Counter(row["object_name"] for row in page.items)
        for row in page.items:
            key = row["object_name"]
            if key in batch and counts[key] == 1 and row["tenant_id"] == tenant_id:
                sources[key] = row
    return sources


def partner_owns_knowledge_source(object_name: str, user_id: str, tenant_id: str) -> bool:
    """Partner API keys retain their existing tenant-scoped access policy."""
    if not user_id or not tenant_id:
        return False
    actor = ServicePrincipal(user_id, tenant_id)
    context = OperationContext("partner-knowledge-source-access", monotonic() + 5)
    with document_quota_ports(actor, context=context) as (catalog, ledger, _):
        source = _knowledge_sources(ledger, [object_name], tenant_id, context).get(object_name)
        if not source:
            return False
        owners = catalog.query(CATALOG, RecordQuery(where=Junction("and", (
            Comparison("knowledge_id", "eq", source["knowledge_id"]),
            Comparison("index_name", "eq", source["index_name"]),
        ))), PageRequest(limit=2), context=context)
        return not owners.next_cursor and len(owners.items) == 1 and owners.items[0].get("tenant_id") == tenant_id


def check_file_access(
    object_name: str,
    user_id: Optional[str],
    caller_tenant_id: Optional[str] = None,
    required_permission: str = "READ",
) -> bool:
    """Check ordinary files. Knowledge reads require a binding from read_file_grants."""
    if str(required_permission or "READ").upper() in {"READ", "READ_ONLY"}:
        return can_read_object(object_name, user_id, caller_tenant_id)

    if not user_id or object_name.startswith(ASSET_OWNER_ATTACHMENTS_PREFIX):
        return False
    if object_name.startswith("workspace/"):
        return can_read_object(object_name, user_id, caller_tenant_id)
    return object_name.startswith((f"attachments/{user_id}/", f"skill-files/{user_id}/"))


def _knowledge_read_grants(names, user_id, tenant_id, *, unavailable):
    context = OperationContext("knowledge-source-read-" + uuid4().hex, monotonic() + 10)
    with document_quota_ports(ServicePrincipal(user_id, tenant_id), context=context) as (_, ledger, _):
        sources = _knowledge_sources(ledger, names, tenant_id, context)

    if not sources:
        return {}

    grouped = defaultdict(list)
    for source in sources.values():
        grouped[source["knowledge_id"]].append(source)
    grants = {}
    with knowledge_resource_ports(tenant_id, user_id, context=context) as records:
        auth = KnowledgeFileAuthorization(records, user_id=user_id)
        for knowledge_id, rows in grouped.items():
            try:
                kb = auth.resolve_knowledge(knowledge_id, edit=False, context=context)
            except ScopeDenied:
                continue
            except Unavailable:
                if unavailable is None:
                    raise
                unavailable.update(row["object_name"] for row in rows)
                continue
            for row in rows:
                if row["index_name"] == kb["index_name"]:
                    grants[row["object_name"]] = (user_id, tenant_id, knowledge_id, row["storage_object_id"])
    return grants


async def read_file_grants(names, user_id, tenant_id, *, unavailable=None) -> dict[str, SourceBinding | None]:
    """Omit denied keys. Authorized ordinary files need no source ticket binding."""
    grants = {}
    sources = []
    for name in dict.fromkeys(names):
        if is_knowledge_source(name):
            sources.append(name)
        elif check_file_access(name, user_id, tenant_id):
            grants[name] = None
    if sources and user_id and tenant_id:
        grants.update(await run_blocking(
            "knowledge-source-read", _knowledge_read_grants, sources, user_id, tenant_id,
            lane="data-process", owner="management.file", unavailable=unavailable,
        ))
    return grants


def check_file_access_batch(
    object_names: List[str],
    user_id: Optional[str],
    caller_tenant_id: Optional[str] = None,
    required_permission: str = "READ",
) -> Dict[str, bool]:
    """
    Batch check file access permissions.

    Args:
        object_names: List of file object names
        user_id: Current user ID
        caller_tenant_id: Caller's tenant ID for ASSET_OWNER path checks

    Returns:
        Dict mapping object_name to access permission (True/False)
    """
    return {
        obj_name: check_file_access(
            obj_name,
            user_id,
            caller_tenant_id,
            required_permission=required_permission,
        )
        for obj_name in object_names
    }
