# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


from time import monotonic
from typing import Dict
from typing import List
from typing import Optional

from contracts.constants.constants import ASSET_OWNER_ATTACHMENTS_PREFIX
from contracts.knowledge import STORAGE_LEDGER_DATASET
from management.services.knowledge_base.source_reference import resolve_storage_reference
from nexent.storage.models import Comparison, Junction, OperationContext, PageRequest, RecordQuery

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.knowledge_catalog import CATALOG
from infrastructure.knowledge_document_quota import document_quota_ports
from infrastructure.object_storage.read_access import (
    can_read_object,
    validate_s3_url_access as validate_s3_url_access,
    validate_urls_access as validate_urls_access,
)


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
    - knowledge_base/*: All authenticated users can read; deletion uses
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
