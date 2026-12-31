# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


import logging
from time import monotonic
from typing import Dict
from typing import List
from typing import Optional
from uuid import uuid4

from contracts.constants.constants import ASSET_OWNER_ATTACHMENTS_PREFIX
from contracts.knowledge.scope import STORAGE_LEDGER_DATASET
from management.services.knowledge_base.file.reader import KnowledgeFileReader
from management.services.knowledge_base.source.reference import resolve_storage_reference
from nexent.storage.models import Comparison, Junction, OperationContext, PageRequest, RecordQuery

from agentos.identity import ServicePrincipal
from infrastructure.storage.knowledge.catalog import CATALOG
from infrastructure.storage.knowledge.document_quota import document_quota_ports
from infrastructure.object_storage.read_access import can_read_object


logger = logging.getLogger(__name__)


def _knowledge_source(object_name: str, actor: ServicePrincipal, context: OperationContext) -> dict | None:
    """Match an exact committed source to one active KB in the caller's tenant."""
    reference = resolve_storage_reference(object_name)
    if reference is None or reference.object_name != object_name:
        return None
    tenant_id = actor.tenant_id
    with document_quota_ports(actor, context=context) as (catalog, ledger, _):
        addresses = ledger.query(STORAGE_LEDGER_DATASET, RecordQuery(where=Junction("and", (
            Comparison("bucket_name", "eq", reference.bucket_name),
            Comparison("object_name", "eq", reference.object_name),
            Comparison("status", "eq", "COMMITTED"),
        ))), PageRequest(limit=2), context=context)
        if addresses.next_cursor or len(addresses.items) != 1:
            return None
        source = addresses.items[0]
        if source.get("tenant_id") != tenant_id or not source.get("knowledge_id") or not source.get("index_name"):
            return None
        owners = catalog.query(CATALOG, RecordQuery(where=Junction("and", (
            Comparison("knowledge_id", "eq", source["knowledge_id"]),
            Comparison("index_name", "eq", source["index_name"]),
        ))), PageRequest(limit=2), context=context)
        if owners.next_cursor or len(owners.items) != 1 or owners.items[0].get("tenant_id") != tenant_id:
            return None
        return source


def partner_owns_knowledge_source(object_name: str, user_id: str, tenant_id: str) -> bool:
    """Partner API keys retain their existing tenant-scoped access policy."""
    if not user_id or not tenant_id:
        return False
    context = OperationContext("partner-knowledge-source-access", monotonic() + 5)
    return _knowledge_source(object_name, ServicePrincipal(user_id, tenant_id), context) is not None


def _can_read_knowledge_source(object_name: str, user_id: str, tenant_id: str | None) -> bool:
    """Require both an exact committed source and live knowledge read permission."""
    if not tenant_id:
        return False
    context = OperationContext("knowledge-source-read-" + uuid4().hex, monotonic() + 5)
    try:
        actor = ServicePrincipal(user_id, tenant_id)
        source = _knowledge_source(object_name, actor, context)
        if source is not None:
            knowledge = KnowledgeFileReader().knowledge(source["index_name"], actor, context=context)
            if all(knowledge.get(k) == source[k] for k in ("tenant_id", "knowledge_id", "index_name")):
                return True
    except Exception as exc:
        # Do not include exception text, object names or signed URLs in audit logs.
        logger.warning("knowledge_source_read_denied operation_id=%s reason=%s",
                       context.operation_id, type(exc).__name__)
        return False
    logger.warning("knowledge_source_read_denied operation_id=%s reason=unresolved_source", context.operation_id)
    return False


def check_file_access(
    object_name: str,
    user_id: Optional[str],
    caller_tenant_id: Optional[str] = None,
    required_permission: str = "READ",
) -> bool:
    """
    Check if user has permission to access the file.

    Access rules:
    - knowledge_base/*: Require a committed source and live KB read access; deletion uses
      the managed object-deletion entry with current KB edit permission
    - attachments/{user_id}/*: Only the owner (user_id) can access
    - images_in_attachments/*: All authenticated users can read; writes are denied
    - workspace/{user_id}/{run_id}/outputs/*: Only the owner can access

    Args:
        object_name: File object name in storage
        user_id: Current user ID
        required_permission: READ for compatibility reads, or EDIT/DELETE for writes

    Returns:
        True if access is allowed, False otherwise
    """
    if not user_id:
        return False

    normalized_permission = str(required_permission or "READ").upper()
    is_read = normalized_permission in {"READ", "READ_ONLY"}

    if is_read:
        if object_name.startswith("knowledge_base/"):
            return _can_read_knowledge_source(object_name, user_id, caller_tenant_id)
        return can_read_object(object_name, user_id, caller_tenant_id)

    if object_name.startswith((ASSET_OWNER_ATTACHMENTS_PREFIX, "knowledge_base/")):
        # KB source writes require the managed object-deletion service's live DAC.
        return False

    if object_name.startswith("images_in_attachments/"):
        return False

    if object_name.startswith("skill-files/"):
        # Generated documents are private to the uploader and must stay user-scoped.
        return object_name.startswith(f"skill-files/{user_id}/")

    if object_name.startswith("workspace/"):
        parts = object_name.split("/")
        return (
            len(parts) >= 5
            and parts[1] == user_id
            and parts[3] == "outputs"
        )

    # Check if file is in user's attachments folder
    # Pattern: attachments/{user_id}/*
    if object_name.startswith(f"attachments/{user_id}/"):
        return True

    return False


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
