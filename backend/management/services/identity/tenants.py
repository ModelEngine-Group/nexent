# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Tenant service for managing tenant operations
"""

import asyncio
import logging
import os
import shutil
import uuid
from typing import Any, Dict, List, Optional

from management.db.skill import repository as skill_db
from management.db.configuration.tenant import create_tenant_with_default_group, get_single_config_info, insert_config, update_config_by_tenant_config_id, get_all_tenant_ids, delete_config_by_tenant_config_id, get_all_configs_by_tenant_id
from management.db.identity.user_tenant import soft_delete_users_by_tenant_id
from management.db.identity.user_tenant import get_users_by_tenant_id
from management.db.identity.group import query_groups_by_tenant, remove_group
from management.services.model.commands import deactivate_tenant_models
from management.services.knowledge_base.deprovision import execute_cleanup, prepare_tenant_cleanup
from management.services.knowledge_base.external_unlink import unlink_datamate_for_tenant
from management.db.agent.repository import query_all_agent_info_by_tenant_id, delete_agent_by_id, delete_agent_relationship
from management.db.mcp.remote import get_mcp_records_by_tenant, delete_mcp_record_by_name_and_url
from management.db.identity.invitation import query_invitations_by_tenant, remove_invitation
from management.db.tool.repository import delete_tools_by_agent_id
from contracts.constants.constants import ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID
from contracts.constants.environment import CONTAINER_SKILLS_PATH, IS_SPEED_MODE, ENABLE_AGENT_WORKBENCH
from contracts.constants.constants import DEFAULT_GROUP_ID, SU_ROLES, TENANT_ADMIN_ROLES, TENANT_ID, TENANT_NAME
from contracts.errors.exceptions import ForbiddenError, NotFoundException, TenantResourceLimitError, UserRegistrationException, ValidationError
from management.services.skill.transfer import install_skills_from_zip_for_tenant
from contracts.constants.environment import CONTAINER_SKILLS_PATH
from contracts.errors.exceptions import (
    ForbiddenError,
    NotFoundException,
    TenantResourceLimitError,
    UserRegistrationException,
    ValidationError,
)
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError
from contracts.access.roles import has_any_role
from permission.authorization.roles import is_super_admin, is_tenant_admin
from management.db.agent.repository import (
    delete_agent_by_id,
    delete_agent_relationship,
    query_all_agent_info_by_tenant_id,
)
from management.db.configuration.tenant import (
    create_tenant_with_default_group,
    delete_config_by_tenant_config_id,
    get_all_configs_by_tenant_id,
    get_all_tenant_ids,
    get_existing_tenant_ids,
    get_single_config_info,
    insert_config,
    tenant_exists,
    update_config_by_tenant_config_id,
)
from management.db.identity.group import query_groups_by_tenant, remove_group
from management.db.identity.invitation import (
    query_invitations_by_tenant,
    remove_invitation,
)
from management.db.identity.user_tenant import get_users_by_tenant_id, soft_delete_users_by_tenant_id
from management.db.mcp.remote import (
    delete_mcp_record_by_name_and_url,
    get_mcp_records_by_tenant,
)
from infrastructure.rdb.model_records import delete_model_record, get_model_records
from management.db.skill import repository as skill_db
from management.db.tool.repository import delete_tools_by_agent_id
from management.services.identity import users as user_service
from management.services.skill.transfer import (
    OFFICIAL_TOOL_PACKAGES,
    install_skills_for_tenant as install_by_ids,
)
from management.services.skill.transfer import install_skills_from_zip_for_tenant

logger = logging.getLogger(__name__)


def _is_displayable_tenant_id(tenant_id: Optional[str]) -> bool:
    """Return whether a tenant id represents a real tenant in management views."""
    normalized_tenant_id = (tenant_id or "").strip()
    return normalized_tenant_id not in {"", DEFAULT_TENANT_ID, ASSET_OWNER_TENANT_ID}


def get_tenant_info(tenant_id: str, *, verified_exists: bool = False) -> Dict[str, Any]:
    """
    Get tenant information by tenant ID.

    Read-only: a missing TENANT_NAME config yields an empty name instead of
    being backfilled, so a concurrent tenant delete cannot be resurrected by
    a read.

    Args:
        tenant_id (str): Tenant ID
        verified_exists (bool): Skip the identity-row check when the caller
            already verified existence through a batched query (listing paths).

    Returns:
        Dict[str, Any]: Tenant information

    Raises:
        NotFoundException: When the tenant identity row does not exist.
    """
    if not _is_displayable_tenant_id(tenant_id):
        return {}

    # A missing identity row means the tenant does not exist (or was deleted).
    if not verified_exists and not tenant_exists(tenant_id):
        raise NotFoundException(f"Tenant {tenant_id} does not exist")

    name_config = get_single_config_info(tenant_id, TENANT_NAME)
    group_config = get_single_config_info(tenant_id, DEFAULT_GROUP_ID)

    tenant_info = {
        "tenant_id": tenant_id,
        "tenant_name": name_config.get("config_value") if name_config else "",
        "default_group_id": group_config.get("config_value") if group_config else ""
    }

    return tenant_info


def get_tenant_info_for_user(
    tenant_id: str,
    *,
    requester_tenant_id: str,
    requester_role: str,
) -> Dict[str, Any]:
    """Get tenant information after enforcing tenant-scoped access."""
    role = requester_role

    if not is_super_admin(role) and tenant_id != requester_tenant_id:
        raise ForbiddenError("Not authorized to access this tenant")
    return get_tenant_info(tenant_id)


def check_tenant_name_exists(tenant_name: str, exclude_tenant_id: Optional[str] = None) -> bool:
    """
    Check if a tenant with the given name already exists

    Args:
        tenant_name (str): Tenant name to check
        exclude_tenant_id (Optional[str]): Tenant ID to exclude from check (for rename operations)

    Returns:
        bool: True if tenant name already exists, False otherwise
    """
    all_tenant_ids = get_all_tenant_ids()

    for tid in all_tenant_ids:
        # Skip if this is the tenant being updated
        if exclude_tenant_id and tid == exclude_tenant_id:
            continue

        # Check if this tenant has the given name
        name_config = get_single_config_info(tid, TENANT_NAME)
        if name_config and name_config.get("config_value") == tenant_name:
            return True

    return False


def get_tenants_paginated(page: int = 1, page_size: int = 20) -> Dict[str, Any]:
    """
    Get tenants with pagination support

    Args:
        page (int): Page number (starting from 1)
        page_size (int): Number of items per page

    Returns:
        Dict[str, Any]: Dictionary containing paginated tenant data and pagination info
    """
    # Exclude virtual/system tenants from admin tenant listings.
    all_tenant_ids = [
        tid for tid in get_all_tenant_ids()
        if _is_displayable_tenant_id(tid)
    ]
    # Exclude ids whose identity row is gone (e.g. stale rows left behind by
    # the earlier deleted-tenant read-backfill bug) from both data and totals.
    # One batched query replaces a per-id lookup and keeps the failure surface
    # at a single query, matching get_all_tenant_ids above.
    existing_set = set(get_existing_tenant_ids(all_tenant_ids))
    existing_tenant_ids = [tid for tid in all_tenant_ids if tid in existing_set]
    total = len(existing_tenant_ids)

    # Calculate pagination
    total_pages = (total + page_size - 1) // page_size if total > 0 else 1
    start_idx = (page - 1) * page_size
    end_idx = start_idx + page_size

    # Get tenant IDs for current page
    page_tenant_ids = existing_tenant_ids[start_idx:end_idx]

    tenants = []
    for tenant_id in page_tenant_ids:
        try:
            # Existence was already verified by the batched query above.
            tenant_info = get_tenant_info(tenant_id, verified_exists=True)
            tenants.append(tenant_info)
        except NotFoundException:
            logging.warning(
                f"Tenant info of {tenant_id} not found. Returning basic tenant structure.")
            tenant_info = {
                "tenant_id": tenant_id,
                "tenant_name": "",
                "default_group_id": ""
            }
            tenants.append(tenant_info)

    return {
        "data": tenants,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages
    }


def get_tenants_paginated_for_user(
    page: int = 1,
    page_size: int = 20,
    *,
    requester_role: str,
) -> Dict[str, Any]:
    """List tenants for platform administrators only."""
    role = requester_role
    if not is_super_admin(role):
        raise ForbiddenError("Only super administrators can list tenants")
    return get_tenants_paginated(page=page, page_size=page_size)


def _register_static_tools(tenant_id: str, actor: str) -> None:
    from management.db.tool.repository import update_tool_table_from_scan_tool_list
    from management.services.tool.discovery import get_langchain_tools, get_local_tools

    update_tool_table_from_scan_tool_list(
        tenant_id=tenant_id, user_id=actor, tool_list=get_local_tools() + get_langchain_tools(),
    )


def _provision_admin(tenant_id, tenant_name, created_by, admin):
    """Commit the initial login, membership and default group with the tenant."""
    from contracts.errors.codes import ErrorCode
    from contracts.errors.exceptions import AppException
    from infrastructure.rdb.client import bound_ambient_session, get_db_session
    from management.db.identity.account import create_account
    from management.db.identity.group import add_user_to_group
    from management.db.identity.user_tenant import insert_user_tenant
    from management.utils.account_passwords import hash_password, validate_password_strength

    password = admin.password.get_secret_value()
    if not validate_password_strength(password):
        raise AppException(ErrorCode.PROFILE_PASSWORD_WEAK)
    password_hash = hash_password(password)
    with get_db_session() as session, bound_ambient_session(session):
        group_id = create_tenant_with_default_group(
            tenant_id=tenant_id, tenant_name=tenant_name, created_by=created_by,
        )
        account = create_account(
            admin.email, password_hash, username=admin.username, created_by=created_by,
            db_session=session, must_change_password=True,
        )
        user_id = account["user_id"]
        insert_user_tenant(user_id, tenant_id, roles=["ADMIN"], created_by=created_by, db_session=session)
        add_user_to_group(group_id, user_id, created_by, db_session=session)
    return group_id, user_id


def create_tenant(
    tenant_name: str,
    created_by: Optional[str] = None,
    skill_ids: Optional[List[int]] = None,
    skill_names: Optional[List[str]] = None,
    locale: Optional[str] = None,
    *, initial_admin=None,
) -> Dict[str, Any]:
    """
    Create a new tenant with default group

    Args:
        tenant_name (str): Tenant name
        created_by (Optional[str]): Created by user ID

    Returns:
        Dict[str, Any]: Created tenant information

    Raises:
        ValidationError: When tenant creation fails or tenant name already exists
    """
    # Generate a random UUID for tenant_id
    tenant_id = str(uuid.uuid4())

    # Validate tenant name
    if not tenant_name or not tenant_name.strip():
        raise ValidationError("Tenant name cannot be empty")

    # Check if tenant name already exists
    if check_tenant_name_exists(tenant_name.strip()):
        raise ValidationError(
            f"Tenant with name '{tenant_name.strip()}' already exists")

    if initial_admin is not None:
        default_group_id, admin_id = _provision_admin(tenant_id, tenant_name.strip(), created_by, initial_admin)

    try:
        if initial_admin is None:
            default_group_id = create_tenant_with_default_group(
                tenant_id=tenant_id,
                tenant_name=tenant_name.strip(),
                created_by=created_by,
            )

        # Install requested skills for the new tenant
        # Prefer skill_names (ZIP-based installation) over skill_ids (legacy record-copy)
        installed_skill_names: List[str] = []
        if skill_names:
            try:
                if OFFICIAL_TOOL_PACKAGES.intersection(name.strip() for name in skill_names):
                    _register_static_tools(tenant_id, created_by or "system")
                installed_skill_names = install_skills_from_zip_for_tenant(
                    skill_names=skill_names,
                    tenant_id=tenant_id,
                    user_id=created_by,
                    locale=locale
                )
            except Exception as e:
                logger.warning(
                    f"Failed to install skills from ZIP for tenant {tenant_id}: {e}")
        elif skill_ids:
            try:
                installed_by_ids = install_by_ids(
                    skill_ids=skill_ids,
                    tenant_id=tenant_id,
                    user_id=created_by
                )
                logger.info(
                    f"Legacy install_skills_for_tenant installed IDs: {installed_by_ids} "
                    f"for tenant {tenant_id}"
                )
            except Exception as e:
                logger.warning(
                    f"Failed to install skills by IDs for tenant {tenant_id}: {e}")

        tenant_info = {
            "tenant_id": tenant_id,
            "tenant_name": tenant_name.strip(),
            "default_group_id": str(default_group_id),
            "installed_skill_names": installed_skill_names,
            **({"initial_admin_id": admin_id} if initial_admin is not None else {}),
        }

        logger.info(
            f"Created tenant {tenant_id} with name '{tenant_name}' and default group {default_group_id}")
        return tenant_info

    except TenantResourceLimitError:
        raise
    except Exception as e:
        logger.error(f"Failed to create tenant {tenant_id}: {str(e)}")
        raise ValidationError(f"Failed to create tenant: {str(e)}")


def update_tenant_info(tenant_id: str, tenant_name: str, updated_by: Optional[str] = None) -> Dict[str, Any]:
    """
    Update tenant information

    If TENANT_NAME config doesn't exist, creates it with the provided name.

    Args:
        tenant_id (str): Tenant ID
        tenant_name (str): New tenant name
        updated_by (Optional[str]): Updated by user ID

    Returns:
        Dict[str, Any]: Updated tenant information

    Raises:
        NotFoundException: When the tenant identity row does not exist
        ValidationError: When tenant name is invalid or update fails
    """
    # Validate tenant name
    if not tenant_name or not tenant_name.strip():
        raise ValidationError("Tenant name cannot be empty")

    # A missing identity row means the tenant does not exist (or was deleted).
    # Reject before any write: without this guard the TENANT_NAME row below
    # was inserted first and only the trailing read raised 404, leaving a
    # name-only ghost row that resurrected the deleted tenant in listings.
    if not tenant_exists(tenant_id):
        raise NotFoundException(f"Tenant {tenant_id} does not exist")

    # Check if tenant name already exists (exclude current tenant)
    if check_tenant_name_exists(tenant_name.strip(), exclude_tenant_id=tenant_id):
        raise ValidationError(
            f"Tenant with name '{tenant_name.strip()}' already exists")

    # Check if tenant name config exists
    name_config = get_single_config_info(tenant_id, TENANT_NAME)
    if not name_config:
        # Tenant config doesn't exist, create it with the provided name
        logger.info(
            f"TENANT_NAME config not found for {tenant_id}, creating new config.")
        tenant_name_data = {
            "tenant_id": tenant_id,
            "config_key": TENANT_NAME,
            "config_value": tenant_name.strip(),
            "created_by": updated_by,
            "updated_by": updated_by
        }
        success = insert_config(tenant_name_data)
        if not success:
            raise ValidationError("Failed to create tenant name configuration")
    else:
        # Update existing config
        success = update_config_by_tenant_config_id(
            name_config["tenant_config_id"],
            tenant_name.strip()
        )
        if not success:
            raise ValidationError("Failed to update tenant name")

    # Return updated tenant information
    updated_tenant = get_tenant_info(tenant_id)
    logger.info(f"Updated tenant {tenant_id} name to '{tenant_name}'")
    return updated_tenant


def update_tenant_info_for_user(
    tenant_id: str,
    tenant_name: str,
    *,
    requester_tenant_id: str,
    requester_role: str,
    updated_by: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Update tenant information after enforcing role and tenant-scoped access.

    Super administrators may update any tenant; tenant administrators may
    only update their own tenant. All other roles are rejected, including
    malformed role values (role helpers fail closed).

    Args:
        tenant_id (str): Target tenant ID
        tenant_name (str): New tenant name
        requester_tenant_id (str): Verified tenant ID of the requester
        requester_role (str): Verified role(s) of the requester
        updated_by (Optional[str]): Updated by user ID

    Returns:
        Dict[str, Any]: Updated tenant information

    Raises:
        ForbiddenError: When the requester is not authorized for the target tenant
        NotFoundException: When the tenant identity row does not exist
        ValidationError: When tenant name is invalid or update fails
    """
    super_admin = is_super_admin(requester_role)
    is_own_tenant_admin = (
        is_tenant_admin(requester_role)
        and tenant_id == requester_tenant_id
    )
    if not (super_admin or is_own_tenant_admin):
        raise ForbiddenError("Not authorized to update this tenant")

    return update_tenant_info(tenant_id=tenant_id, tenant_name=tenant_name, updated_by=updated_by)


async def _delete_skills_for_tenant(tenant_id: str, actor: str) -> None:
    """
    Delete all skills, skill instances, and local skill files for a tenant.

    This performs cascade cleanup of:
    - All skill instances (ag_skill_instance_t) for the tenant
    - All skills (ag_skill_info_t) for the tenant
    - All local skill directories and files under CONTAINER_SKILLS_PATH/{tenant_id}/

    Args:
        tenant_id: Tenant ID to delete skills for
        actor: User ID performing the deletion (for audit trail)
    """
    logger.info(f"Deleting skills and local files for tenant {tenant_id}")

    # 1. Soft-delete all skill instances for the tenant (regardless of skill source)
    try:
        deleted_count = skill_db.delete_skill_instances_by_tenant(
            tenant_id, actor)
        logger.info(
            f"Soft-deleted {deleted_count} skill instances for tenant {tenant_id}")
    except Exception as e:
        logger.warning(
            f"Failed to soft-delete skill instances for tenant {tenant_id}: {str(e)}")

    # 2. Soft-delete all skills for the tenant. A listing failure must not
    # abort the cascade (later steps would leave a partially deleted tenant);
    # it only skips per-skill cleanup, keeping the best-effort semantics of
    # the other cascade sub-steps.
    try:
        skills = skill_db.list_skills(tenant_id)
    except Exception as e:
        logger.warning(
            f"Failed to list skills for tenant {tenant_id}, skipping skill soft-deletion: {str(e)}")
        skills = []
    for skill in skills:
        try:
            skill_name = skill.get("name")
            if skill_name:
                skill_db.delete_skill(skill_name, tenant_id, actor)
                logger.info(
                    f"Soft-deleted skill '{skill_name}' for tenant {tenant_id}")
        except Exception as e:
            logger.warning(
                f"Failed to soft-delete skill {skill.get('name')}: {str(e)}")

    # 3. Delete the tenant's local skill directory and all its contents
    if CONTAINER_SKILLS_PATH:
        tenant_skill_root = os.path.join(CONTAINER_SKILLS_PATH, tenant_id)
        if os.path.exists(tenant_skill_root):
            try:
                shutil.rmtree(tenant_skill_root)
                logger.info(
                    f"Deleted tenant skill root directory: {tenant_skill_root}")
            except Exception as e:
                logger.warning(
                    f"Failed to delete tenant skill root directory {tenant_skill_root}: {str(e)}")


async def delete_tenant(tenant_id: str, deleted_by: Optional[str] = None) -> bool:
    """
    Delete tenant and all associated resources

    This performs cascade deletion of:
    - All users in the tenant (soft delete)
    - All groups in the tenant
    - All models in the tenant
    - All knowledge bases in the tenant
    - All agents in the tenant (including tool instances)
    - All skills, skill instances, and local skill files for the tenant
    - All MCP configurations in the tenant
    - All invitation codes in the tenant
    - All tenant configurations

    Args:
        tenant_id (str): Tenant ID to delete
        deleted_by (Optional[str]): User who initiated the deletion

    Returns:
        bool: True if deletion was successful

    Raises:
        NotFoundException: When tenant does not exist
        ValidationError: When deletion fails
    """
    # Validate tenant exists via its identity row; a stale name-only config row
    # (e.g. left behind by an earlier read-backfill bug) must not make deletion pass.
    if not tenant_exists(tenant_id):
        # The id is not a tenant, but historical ghost name-only rows may still
        # hold it visible to other consumers. Purge them so the ghost is gone
        # instead of merely 404ing, then report the missing tenant.
        ghost_name_config = get_single_config_info(tenant_id, TENANT_NAME)
        if ghost_name_config:
            ghost_config_id = ghost_name_config.get("tenant_config_id")
            logger.warning(
                f"Purging ghost tenant {tenant_id}: soft-deleting name-only config row {ghost_config_id}")
            delete_config_by_tenant_config_id(ghost_config_id)
        raise NotFoundException(f"Tenant {tenant_id} does not exist")

    logger.info(
        f"Starting cascade deletion for tenant {tenant_id} by {deleted_by}")

    try:
        # Stop before the local cascade if Runtime cannot confirm model cleanup.
        await deactivate_tenant_models(deleted_by or "system", tenant_id)

        # Shared resources have their own SU tenant authority; creators need not remain active.
        shared_cleanup = await prepare_tenant_cleanup(tenant_id, deleted_by)
        await unlink_datamate_for_tenant(tenant_id, deleted_by)

        # 1. Deactivate all users in the tenant (full cleanup including local identity disablement)
        logger.info(f"Deactivating users for tenant {tenant_id}")
        users_result = get_users_by_tenant_id(
            tenant_id, page=1, page_size=10000, email_required=False)
        users = users_result.get("users", [])

        if users:
            # Every authority needs the original live issuer and owner, including a tenant-local SU.
            private_cleanup = {}
            for user in users:
                if user.get('user_id'):
                    private_cleanup[user['user_id']] = await user_service.prepare_private_cleanup(
                        user['user_id'], tenant_id, deleted_by, purpose='tenant_deletion')
            soft_delete_users_by_tenant_id(tenant_id, deleted_by)
            async def delete_single_user(user: Dict[str, Any]) -> None:
                user_id = user.get("user_id")
                if user_id:
                    try:
                        await user_service.delete_user_and_cleanup(
                            user_id, tenant_id, actor_id=deleted_by, membership_removed=True,
                            private_cleanup=private_cleanup[user_id])
                        logger.info(
                            f"Deactivated user {user_id} for tenant {tenant_id}")
                    except Exception as e:
                        logger.warning(
                            f"Failed to deactivate user {user_id}: {str(e)}")

            # Concurrently delete all users
            await asyncio.gather(*[delete_single_user(user) for user in users])

        # 2. Delete all groups in the tenant
        logger.info(f"Deleting groups for tenant {tenant_id}")
        groups = query_groups_by_tenant(tenant_id, page=1, page_size=10000)
        for group in groups.get("data", []):
            try:
                remove_group(group["group_id"], deleted_by)
            except Exception as e:
                logger.warning(
                    f"Failed to delete group {group.get('group_id')}: {str(e)}")

        # Confirm only known terminal cleanup; admitted pending parents remain discoverable.
        cleanup_result = await execute_cleanup(shared_cleanup)
        logger.info("Tenant KB cleanup for %s: %s", tenant_id, cleanup_result)

        # 4. Delete all agents in the tenant (including related data)
        logger.info(f"Deleting agents for tenant {tenant_id}")
        agents = query_all_agent_info_by_tenant_id(tenant_id, version_no=0)
        for agent in agents:
            try:
                agent_id = agent.get("agent_id")
                # Delete tool instances first
                delete_tools_by_agent_id(
                    agent_id,
                    tenant_id,
                    deleted_by or "system",
                    version_no=0,
                    allow_system=True,
                )
                # Delete agent relationships
                delete_agent_relationship(
                    agent_id,
                    tenant_id,
                    deleted_by or "system",
                    version_no=0,
                    allow_system=True,
                )
                # Delete the agent
                delete_agent_by_id(agent_id, tenant_id, deleted_by or "system")
            except Exception as e:
                logger.warning(
                    f"Failed to delete agent {agent.get('agent_id')}: {str(e)}")

        # Also delete published agents (version_no >= 1)
        agents_published = query_all_agent_info_by_tenant_id(
            tenant_id, version_no=1)
        for agent in agents_published:
            try:
                agent_id = agent.get("agent_id")
                delete_tools_by_agent_id(
                    agent_id,
                    tenant_id,
                    deleted_by or "system",
                    version_no=1,
                    allow_system=True,
                )
                delete_agent_relationship(
                    agent_id,
                    tenant_id,
                    deleted_by or "system",
                    version_no=1,
                    allow_system=True,
                )
                delete_agent_by_id(agent_id, tenant_id, deleted_by or "system")
            except Exception as e:
                logger.warning(
                    f"Failed to delete published agent {agent.get('agent_id')}: {str(e)}")

        # 5b. Delete all skills, skill instances, and local skill files for the tenant
        await _delete_skills_for_tenant(tenant_id, deleted_by or "system")

        # 5. Delete all MCP configurations in the tenant
        logger.info(f"Deleting MCP records for tenant {tenant_id}")
        mcp_list = get_mcp_records_by_tenant(tenant_id)
        for mcp in mcp_list:
            try:
                delete_mcp_record_by_name_and_url(
                    mcp["mcp_name"],
                    mcp["mcp_server"],
                    tenant_id,
                    deleted_by or "system"
                )
            except Exception as e:
                logger.warning(
                    f"Failed to delete MCP {mcp.get('mcp_id')}: {str(e)}")

        # 6. Delete all invitation codes in the tenant
        logger.info(f"Deleting invitations for tenant {tenant_id}")
        invitations = query_invitations_by_tenant(tenant_id)
        for invitation in invitations:
            try:
                remove_invitation(invitation["invitation_id"], deleted_by)
            except Exception as e:
                logger.warning(
                    f"Failed to delete invitation {invitation.get('invitation_id')}: {str(e)}")

        # 7. Delete all tenant configurations (must be done last)
        logger.info(f"Deleting tenant configurations for tenant {tenant_id}")
        # Delete all config records for this tenant
        all_configs = get_all_configs_by_tenant_id(tenant_id)
        for config in all_configs:
            try:
                delete_config_by_tenant_config_id(config["tenant_config_id"])
            except Exception as e:
                logger.warning(
                    f"Failed to delete config {config.get('tenant_config_id')}: {str(e)}")

        logger.info(
            f"Successfully deleted tenant {tenant_id} and all associated resources")
        return True

    except (RuntimeServiceUnavailableError, RuntimeServiceTimeoutError) as e:
        # Transient Runtime transport failure: the local cascade has not started,
        # so propagate the domain error for the API to map to 503/504 with its
        # real cause instead of disguising it as a client-error 400.
        logger.error(f"Tenant deletion aborted before local cascade for tenant {tenant_id}: {str(e)}")
        raise
    except Exception as e:
        logger.error(f"Failed to delete tenant {tenant_id}: {str(e)}")
        raise ValidationError(f"Failed to delete tenant: {str(e)}")
