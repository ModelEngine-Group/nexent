# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


from time import monotonic
from typing import Dict, List, Optional

from infrastructure.object_storage.read_access import can_read_object
from infrastructure.storage.knowledge.catalog import CATALOG
from infrastructure.storage.knowledge.document_quota import document_quota_ports
from nexent.storage.models import Comparison, Junction, OperationContext, PageRequest, RecordQuery

from agentos.identity import ServicePrincipal
from contracts.constants.constants import ASSET_OWNER_ATTACHMENTS_PREFIX
from contracts.file.tickets import SourceBinding, is_knowledge_source
from contracts.knowledge.scope import STORAGE_LEDGER_DATASET
from management.services.knowledge_base.source.reference import resolve_storage_reference


def partner_owns_knowledge_source(object_name: str, user_id: str, tenant_id: str) -> bool:
    """Match an exact committed source to one active KB in the caller's tenant."""
    reference = resolve_storage_reference(object_name)
    if not user_id or not tenant_id or reference is None:
        return False

    actor = ServicePrincipal(user_id, tenant_id)
    context = OperationContext("partner-knowledge-source-access", monotonic() + 5)
    with document_quota_ports(actor, context=context) as (catalog, ledger, _):
        addresses = ledger.query(STORAGE_LEDGER_DATASET, RecordQuery(where=Junction("and", (
            Comparison("bucket_name", "eq", reference.bucket_name),
            Comparison("object_name", "eq", reference.object_name),
            Comparison("status", "eq", "COMMITTED"),
        ))), PageRequest(limit=2), context=context)
        if addresses.next_cursor or len(addresses.items) != 1:
            return False
        source = addresses.items[0]
        if source.get("tenant_id") != tenant_id or not source.get("knowledge_id") or not source.get("index_name"):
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
    """
    Check if user has permission to access the file.

    Access rules:
    - knowledge_base/*: Requires a separate, live source authorization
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
    if not user_id or is_knowledge_source(object_name):
        return False

    normalized_permission = str(required_permission or "READ").upper()
    is_read = normalized_permission in {"READ", "READ_ONLY"}

    if is_read:
        return can_read_object(object_name, user_id, caller_tenant_id)

    if object_name.startswith(ASSET_OWNER_ATTACHMENTS_PREFIX):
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


async def read_file_grants(names, user_id, tenant_id, *, unavailable=None) -> dict[str, SourceBinding | None]:
    """Omit denied keys. Authorized ordinary files need no source ticket binding."""
    from management.services.file.source.authorization import source_read_bindings

    grants = {}
    sources = []
    for name in dict.fromkeys(names):
        if is_knowledge_source(name):
            sources.append(name)
        elif check_file_access(name, user_id, tenant_id):
            grants[name] = None
    if sources:
        grants.update(await source_read_bindings(sources, user_id, tenant_id, unavailable=unavailable))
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
