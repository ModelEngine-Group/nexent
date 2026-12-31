# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


import asyncio
import logging
import os
import random
import socket
import tempfile
from contextlib import AsyncExitStack, ExitStack
from typing import Awaitable, Callable

from fastmcp import Client
from fastmcp.client.transports import SSETransport, StreamableHttpTransport

from contracts.constants.constants import PERMISSION_READ
from contracts.constants.environment import NEXENT_MCP_DOCKER_IMAGE
from contracts.errors.exceptions import (
    MCPConnectionError,
    MCPContainerError,
    McpNameConflictError,
    MCPNameIllegal,
    McpNotFoundError,
    McpPortConflictError,
    McpValidationError,
)
from contracts.agent.tool import MCPConfigRequest
from web.client import create_httpx_client
from infrastructure.mcp_access import (
    mcp_created_by,
    mcp_grant_items,
    mcp_permission_from_grant,
    resolve_mcp_grant,
    resolve_mcp_grants,
)
from infrastructure.rdb.account_access import get_user_role_by_tenant
from management.db.identity.group import query_group_ids_by_user
from management.db.identity.user_tenant import get_user_email_map
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.db.mcp.market import (
    get_mcp_market_record_by_source_mcp_id,
    update_mcp_market_record,
)
from management.db.mcp.remote import (
    check_enabled_mcp_name_exists,
    check_mcp_name_exists,
    create_mcp_record,
    delete_mcp_record_by_container_id,
    delete_mcp_record_by_id,
    get_mcp_authorization_token_by_name_and_url,
    get_mcp_custom_headers_by_name_and_url,
    get_mcp_record_by_id_and_tenant,
    get_mcp_records_by_tenant,
    update_mcp_record_by_name_and_url,
    update_mcp_record_container_fields_by_id,
    update_mcp_record_enabled_by_id,
    update_mcp_record_manage_fields_by_id,
    update_mcp_record_registry_json_by_id,
    update_mcp_record_status_by_id,
    update_mcp_status_by_name_and_url,
)
from management.db.tag.repository import TagManagementDB
from management.db.tool.repository import set_mcp_tools_unavailable
from management.services.mcp.access import require_mcp_edit
from management.services.mcp.common import (
    logger,
)
from management.services.mcp.containers import MCPContainerManager
from management.services.mcp.health import (
    _format_mcp_connection_error,
    _iter_exception_chain,
    _mcp_protocol_connect,
    _mcp_protocol_health_check,
    check_mcp_health_and_update_db,
    check_mcp_service_health,
    mcp_server_health,
    test_mcp_connection,
)
from management.services.mcp.provisioning import (
    _is_container_record,
    add_container_mcp_service,
    check_container_port_conflict,
    check_container_port_conflict_records,
    check_runtime_host_port_available,
    suggest_container_port,
    upload_and_start_mcp_image,
)
from management.services.mcp.registration import (
    _build_mcp_headers,
    _check_mcp_connectivity,
    _openapi_tool_names,
    add_mcp_service,
    add_remote_mcp_server_list,
)
from management.services.mcp.tools import (
    list_mcp_service_tools_by_id,
    refresh_mcp_service_tool_count,
)
from management.services.tool.configuration import (
    _refresh_openapi_services_in_mcp,
    delete_openapi_service,
)
from permission.authorization.grants import GrantAction


async def update_remote_mcp_server_list(
    update_data, tenant_id: str, user_id: str
) -> None:
    """Update an existing remote MCP server record.

    Args:
        update_data: MCPUpdateRequest containing current and new values
        tenant_id: Tenant ID
        user_id: User ID

    Raises:
        MCPNameIllegal: If the new MCP name already exists
        MCPConnectionError: If the new MCP server URL is not accessible
    """
    if not check_mcp_name_exists(
        mcp_name=update_data.current_service_name, tenant_id=tenant_id
    ):
        raise MCPNameIllegal("MCP name does not exist")

    if update_data.new_service_name != update_data.current_service_name:
        if check_mcp_name_exists(
            mcp_name=update_data.new_service_name, tenant_id=tenant_id
        ):
            raise MCPNameIllegal("New MCP name already exists")

    authorization_token = update_data.new_authorization_token
    custom_headers = getattr(update_data, "custom_headers", None)

    try:
        status = await mcp_server_health(
            remote_mcp_server=update_data.new_mcp_url,
            authorization_token=authorization_token,
            custom_headers=custom_headers,
        )
    except BaseException:
        status = False

    if not status:
        raise MCPConnectionError("New MCP server connection failed")

    update_mcp_record_by_name_and_url(
        update_data=update_data, tenant_id=tenant_id, user_id=user_id, status=status
    )


def update_mcp_service(
    *,
    tenant_id: str,
    user_id: str,
    mcp_id: int,
    new_name: str | None,
    description: str | None,
    server_url: str | None,
    authorization_token: str | None,
    custom_headers: dict | None,
    config_json: dict | None,
    tags: list | None,
    market_id: int | None,
    group_ids: str | None = None,
    ingroup_permission: str | None = None,
    shared_fields: dict | None = None,
    ssl_verify: bool | None = None,
    grant=None,
) -> bool:
    """Update an MCP service record and report whether the tool catalog needs a scan.

    Args:
        tenant_id: Tenant ID
        user_id: User ID
        mcp_id: MCP record ID
        new_name: New MCP service name
        description: MCP service description
        server_url: New MCP server URL
        authorization_token: Authorization token
        custom_headers: Custom HTTP headers
        config_json: MCP configuration JSON
        tags: MCP tags
        market_id: Linked market record ID
        group_ids: Legacy comma-separated group IDs; converted into grants
        ingroup_permission: Legacy permission level: EDIT, READ_ONLY, PRIVATE
        ssl_verify: Whether to verify the remote MCP server TLS certificate;
            None keeps the stored value
        grant: Explicit grants of the service; wins over the two legacy fields.
            A request without ``grant`` and without the legacy fields keeps the
            stored grants.

    Raises:
        McpNotFoundError: If MCP record is not found, or the caller holds no grant
        ForbiddenError: If the caller may only view the MCP service
        ValidationError: If the requested grants are not valid
    """
    current_record = require_mcp_edit(mcp_id=mcp_id, tenant_id=tenant_id, user_id=user_id)

    if _is_container_record(current_record) and not (server_url or "").strip():
        server_url = current_record.get("mcp_server") or server_url

    # Check name uniqueness (exclude the current record itself)
    if new_name is not None and new_name != current_record.get("mcp_name"):
        if check_mcp_name_exists(mcp_name=new_name, tenant_id=tenant_id):
            logger.error(f"MCP name already exists: {new_name} in tenant {tenant_id}")
            raise McpNameConflictError("MCP name already exists")

    current_config_json = (
        current_record.get("config_json")
        if isinstance(current_record.get("config_json"), dict)
        else None
    )
    next_config_json = config_json if config_json is not None else current_config_json

    next_market_id = (
        market_id if market_id is not None else current_record.get("market_id")
    )

    # ``grant`` wins over the legacy fields; neither present leaves the stored grants untouched.
    grant_items = mcp_grant_items(
        {"grant": grant, "group_ids": group_ids, "ingroup_permission": ingroup_permission}, current_record,
    )

    # Grant-only requests have no name. Identify API edits from the stored record
    # so a replacement document cannot silently bypass the converter.
    is_api_edit = (
        new_name is not None and "openapi" in (current_config_json or {}) and not _is_container_record(current_record)
    )
    original_name = current_record.get("mcp_name")
    if is_api_edit:
        if server_url is None:
            server_url = current_record.get("mcp_server")
        if custom_headers is None:
            custom_headers = current_record.get("custom_headers")
    register = is_api_edit and (
        new_name != original_name
        or server_url != current_record.get("mcp_server")
        or (custom_headers or {}) != (current_record.get("custom_headers") or {})
        or next_config_json != current_config_json
    )
    with ExitStack() as edit:
        registry_json = None
        if register:
            from management.db.tool.outer_api import try_openapi_registration_lock
            from management.services.mcp.openapi import register_openapi_for_save

            if not edit.enter_context(try_openapi_registration_lock(tenant_id, original_name, new_name)):
                raise McpNameConflictError("MCP service changed during update")
            edit.enter_context(register_openapi_for_save(
                tenant_id=tenant_id, user_id=user_id, original_name=original_name, service_name=new_name,
                openapi_json=next_config_json, server_url=server_url, headers_template=custom_headers,
                service_description=description,
            ))
            registry_json = dict(current_record.get("registry_json") or {})
            registry_json["_toolNames"] = _openapi_tool_names(next_config_json)

        update_mcp_record_manage_fields_by_id(
            mcp_id=mcp_id,
            tenant_id=tenant_id,
            user_id=user_id,
            name=new_name,
            description=description,
            server_url=server_url,
            source=(current_record.get("source") or "local"),
            authorization_token=authorization_token,
            custom_headers=custom_headers,
            config_json=next_config_json,
            tags=tags,
            market_id=next_market_id,
            group_ids=group_ids,
            ingroup_permission=ingroup_permission,
            shared_fields=shared_fields,
            ssl_verify=ssl_verify,
            grant_items=grant_items,
            registry_json=registry_json,
            expected_api_record=current_record if is_api_edit else None,
        )
    return register


async def update_mcp_service_enabled(
    *,
    tenant_id: str,
    user_id: str,
    mcp_id: int,
    enabled: bool,
) -> None:
    """Enable or disable an MCP service.

    Args:
        tenant_id: Tenant ID
        user_id: User ID
        mcp_id: MCP record ID
        enabled: True to enable, False to disable

    Raises:
        McpNotFoundError: If MCP record is not found, or the caller holds no grant
        ForbiddenError: If the caller may only view the MCP service
        McpNameConflictError: If an enabled service with the same name exists
        McpPortConflictError: If the container port is not available
        MCPConnectionError: If MCP connection fails
    """
    current_record = require_mcp_edit(mcp_id=mcp_id, tenant_id=tenant_id, user_id=user_id)

    if enabled:
        current_name = current_record.get("mcp_name")
        if current_name:
            records = get_mcp_records_by_tenant(tenant_id=tenant_id)
            for record in records:
                if int(record.get("mcp_id") or 0) == mcp_id:
                    continue
                record_name = record.get("mcp_name")
                is_enabled = bool(record.get("enabled"))
                if is_enabled and record_name == current_name:
                    raise McpNameConflictError(
                        "An enabled service already uses this name"
                    )

    authorization_token = current_record.get("authorization_token")
    custom_headers = (
        current_record.get("custom_headers")
        if isinstance(current_record.get("custom_headers"), dict)
        else None
    )
    ssl_verify = current_record.get("ssl_verify", True)

    config_json = current_record.get("config_json")
    # Uploaded images have no rebuild configuration. Toggle their availability
    # and retain the running container ID for deletion.
    if _is_container_record(current_record) and config_json:
        if enabled:
            port = current_record.get("container_port")
            if port is None:
                raise McpValidationError(
                    "Container port is missing, cannot rebuild container"
                )

            # Clean up any existing container before starting a new one
            old_container_id = current_record.get("container_id")
            if old_container_id:
                try:
                    await MCPContainerManager().stop_mcp_container(old_container_id)
                    logger.info(
                        "Stopped existing container %s before re-enabling",
                        old_container_id,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to stop existing container %s: %s",
                        old_container_id,
                        exc,
                    )

            if not check_runtime_host_port_available(port):
                # Orphan container recovery: when the port is in use but the DB has no
                # container_id (e.g. the previous enable request was aborted right after
                # the container started but before the DB write), try to find and stop
                # any MCP container occupying this port.
                try:
                    orphan_manager = MCPContainerManager()
                    for candidate in orphan_manager.list_mcp_containers(
                        tenant_id=tenant_id
                    ):
                        if str(candidate.get("host_port")) == str(port):
                            logger.warning(
                                "Found orphan container %s on port %s, stopping it",
                                candidate.get("container_id"),
                                port,
                            )
                            await orphan_manager.stop_mcp_container(
                                candidate["container_id"]
                            )
                            break
                except Exception as cleanup_exc:
                    logger.warning(
                        "Failed to clean up orphan container on port %s: %s",
                        port,
                        cleanup_exc,
                    )

                if not check_runtime_host_port_available(port):
                    raise McpPortConflictError(f"Port {port} is already in use")

            if not isinstance(config_json, dict):
                raise McpValidationError(
                    "Container configuration is missing, cannot rebuild container"
                )

            try:
                mcp_config = MCPConfigRequest(**config_json)
            except Exception as exc:
                raise McpValidationError(f"Invalid container configuration: {exc}")

            servers = mcp_config.mcpServers
            if not servers or len(servers) != 1:
                raise McpValidationError("Exactly one mcpServers entry is required")
            _, config = next(iter(servers.items()))
            command = config.command
            if not command:
                raise McpValidationError("command is required")

            env_vars = dict(config.env or {})
            if authorization_token:
                env_vars["authorization_token"] = authorization_token

            full_command = [
                "python",
                "-m",
                "mcp_proxy",
                "--host",
                "0.0.0.0",
                "--port",
                str(port),
                "--transport",
                "streamablehttp",
                "--",
                command,
                *(config.args or []),
            ]

            container_manager = MCPContainerManager()
            container_info = await container_manager.start_mcp_container(
                service_name=current_record.get("mcp_name"),
                tenant_id=tenant_id,
                user_id=user_id,
                env_vars=env_vars,
                host_port=port,
                image=NEXENT_MCP_DOCKER_IMAGE,
                full_command=full_command,
            )

            next_server_url = container_info.get("mcp_url")
            next_container_id = container_info.get("container_id")
            next_container_port = container_info.get("host_port") or port

            health_ok = False
            MCP_CONTAINER_HEALTH_CHECK_ATTEMPTS = 10
            MCP_CONTAINER_HEALTH_CHECK_DELAY_SECONDS = 0.5
            for attempt in range(MCP_CONTAINER_HEALTH_CHECK_ATTEMPTS):
                try:
                    health_ok = await mcp_server_health(
                        remote_mcp_server=next_server_url,
                        authorization_token=authorization_token,
                        custom_headers=custom_headers,
                    )
                except MCPConnectionError:
                    health_ok = False
                if health_ok:
                    break
                if attempt < MCP_CONTAINER_HEALTH_CHECK_ATTEMPTS - 1:
                    await asyncio.sleep(MCP_CONTAINER_HEALTH_CHECK_DELAY_SECONDS)

            if not health_ok:
                if next_container_id:
                    try:
                        await MCPContainerManager().stop_mcp_container(
                            next_container_id
                        )
                    except Exception as exc:
                        logger.warning(
                            f"Failed to stop unhealthy container {next_container_id}: {exc}"
                        )
                update_mcp_record_container_fields_by_id(
                    mcp_id=mcp_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    container_id=None,
                    container_port=port,
                    mcp_server=next_server_url,
                    status=False,
                )
                raise MCPConnectionError("MCP connection failed")

            update_mcp_record_container_fields_by_id(
                mcp_id=mcp_id,
                tenant_id=tenant_id,
                user_id=user_id,
                container_id=next_container_id,
                container_port=next_container_port,
                mcp_server=next_server_url,
                status=True,
            )
        else:
            current_container_id = current_record.get("container_id")
            if current_container_id:
                try:
                    manager = MCPContainerManager()
                    if await manager.stop_mcp_container(current_container_id):
                        current_container_id = None
                except Exception as exc:
                    logger.warning(
                        f"Failed to stop container {current_container_id}: {exc}"
                    )
            update_mcp_record_container_fields_by_id(
                mcp_id=mcp_id,
                tenant_id=tenant_id,
                user_id=user_id,
                container_id=current_container_id,
                container_port=current_record.get("container_port"),
                mcp_server=current_record.get("mcp_server"),
                status=None,
            )
    elif enabled:
        server_url = current_record.get("mcp_server")
        # Skip MCP protocol check for API-type MCPs
        api_type = isinstance(config_json, dict) and "openapi" in config_json
        if api_type:
            update_mcp_record_status_by_id(
                mcp_id=mcp_id,
                tenant_id=tenant_id,
                user_id=user_id,
                status=True,
            )
        else:
            health_ok = await mcp_server_health(
                remote_mcp_server=server_url,
                authorization_token=authorization_token,
                custom_headers=custom_headers,
                ssl_verify=ssl_verify,
            )
            update_mcp_record_status_by_id(
                mcp_id=mcp_id,
                tenant_id=tenant_id,
                user_id=user_id,
                status=bool(health_ok),
            )
            if not health_ok:
                raise MCPConnectionError("MCP connection failed")

    update_mcp_record_enabled_by_id(
        mcp_id=mcp_id,
        tenant_id=tenant_id,
        user_id=user_id,
        enabled=enabled,
    )


async def delete_mcp_service(
    *,
    tenant_id: str,
    user_id: str,
    mcp_id: int,
) -> None:
    """Delete an MCP service by ID.

    Args:
        tenant_id: Tenant ID
        user_id: User ID
        mcp_id: MCP record ID

    Raises:
        McpNotFoundError: If MCP record is not found
    """
    current_record = get_mcp_record_by_id_and_tenant(mcp_id=mcp_id, tenant_id=tenant_id)
    if not current_record:
        raise McpNotFoundError("MCP record not found")
    from contracts.errors.exceptions import ForbiddenError
    from management.services.mcp.permission import can_edit_mcp_record

    identity = get_user_tenant_by_user_id(user_id) or {}
    groups = query_group_ids_by_user(user_id) or []
    if not can_edit_mcp_record(current_record, user_id, identity.get("user_role", ""), groups):
        raise ForbiddenError("MCP service is read-only")

    container_id = current_record.get("container_id")
    if container_id:
        try:
            manager = MCPContainerManager()
            await manager.stop_mcp_container(container_id=container_id)
        except Exception as exc:
            logger.warning(
                f"Failed to stop container: {exc}, but continue to delete MCP record"
            )

    is_openapi_service = (
        isinstance(current_record.get("config_json"), dict)
        and "openapi" in current_record["config_json"]
    )

    if is_openapi_service:
        # API-to-MCP services have a separate service record and all their
        # persisted tools use the shared ``outer-apis`` usage value.
        try:

            delete_openapi_service(
                service_name=current_record.get("mcp_name") or "",
                tenant_id=tenant_id,
                user_id=user_id,
            )
            _refresh_openapi_services_in_mcp(tenant_id)
        except Exception as exc:
            logger.warning(
                f"Failed to remove API-to-MCP service '{current_record.get('mcp_name')}': {exc}"
            )
    # Hide the deleted MCP's tools and remove their editable agent draft bindings.
    # Cleanup must succeed before the MCP record is deleted to avoid stale bindings.
    set_mcp_tools_unavailable(
        tenant_id=tenant_id,
        mcp_server_name=(
            "outer-apis" if is_openapi_service else current_record.get("mcp_name") or ""
        ),
        user_id=user_id,
    )

    delete_mcp_record_by_id(
        mcp_id=mcp_id,
        tenant_id=tenant_id,
        user_id=user_id,
    )

    TagManagementDB.soft_delete_resource_assignments(
        tenant_id, "mcp_service", str(mcp_id), user_id
    )


async def delete_mcp_by_container_id(
    tenant_id: str, user_id: str, container_id: str
) -> None:
    """Soft delete MCP record associated with a specific container ID."""
    # Hide the deleted MCP's tools and remove their editable agent draft bindings.
    deleted_mcp_id = None
    for record in get_mcp_records_by_tenant(tenant_id=tenant_id):
        if str(record.get("container_id") or "") == str(container_id):
            deleted_mcp_id = record.get("mcp_id")
            set_mcp_tools_unavailable(
                tenant_id=tenant_id,
                mcp_server_name=record.get("mcp_name") or "",
                user_id=user_id,
            )
            break

    delete_mcp_record_by_container_id(
        container_id=container_id,
        tenant_id=tenant_id,
        user_id=user_id,
    )
    if deleted_mcp_id is not None:

        TagManagementDB.soft_delete_resource_assignments(
            tenant_id, "mcp_service", str(deleted_mcp_id), user_id
        )


def load_visible_mcp_records(
    tenant_id: str, user_id: str | None, *, strict: bool = False,
) -> tuple[list[dict], dict]:
    """Return the tenant's MCP records with a map of ``mcp_id`` to the caller's access.

    ``user_id=None`` is the inventory read and returns every record with an
    empty access map. Otherwise a record is returned only when the caller
    holds a grant, and the map holds that grant. When the grant lookup fails,
    ``strict`` re-raises and otherwise only the caller's own records are kept.
    """
    mcp_records = get_mcp_records_by_tenant(tenant_id=tenant_id)
    if not user_id:
        return mcp_records, {}
    try:
        user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
        grants = resolve_mcp_grants(
            mcp_records, tenant_id=tenant_id, user_id=user_id, user_role=user_role,
        )
    except Exception:
        if strict:
            raise
        logger.warning(
            f"[MCP grant lookup] failed for user_id={user_id} in tenant {tenant_id}, "
            f"keeping only the caller's own records",
            exc_info=True,
        )
        grants = {
            record.get("mcp_id"): GrantAction.EDIT
            for record in mcp_records if mcp_created_by(record) == user_id
        }
    return [record for record in mcp_records if grants.get(record.get("mcp_id")) is not None], grants


def list_visible_mcp_records(
    tenant_id: str, user_id: str | None, *, strict: bool = False,
) -> tuple[list[dict], list[str] | None]:
    """Load the MCP records a user may see, without querying container status.

    Access comes from the unified grant table. The second element is kept for
    older callers and is always ``None``: group membership no longer decides
    visibility on its own.
    """
    records, _ = load_visible_mcp_records(tenant_id, user_id, strict=strict)
    return records, None


async def get_remote_mcp_server_list(
    tenant_id: str,
    user_id: str | None = None,
    is_need_auth: bool = True,
    *,
    include_author: bool = False,
) -> list[dict]:
    """Get visible remote MCP servers with connection and container details.

    ``user_id=None`` is the inventory read: every record of the tenant, read-only.
    """
    mcp_records, grants = load_visible_mcp_records(tenant_id, user_id)
    mcp_records_list = []

    author_emails = {}
    if include_author:
        creator_ids = {mcp_created_by(record) for record in mcp_records}
        author_emails = get_user_email_map([creator_id for creator_id in creator_ids if creator_id])

    market_ids = list({record["market_id"] for record in mcp_records if record.get("market_id") is not None})
    shared_market_ids = set()
    if market_ids:
        from management.db.mcp.market import get_shared_mcp_market_ids
        shared_market_ids = get_shared_mcp_market_ids(market_ids)

    container_status_map = {}
    try:
        manager = MCPContainerManager()
        for container in manager.list_mcp_containers(tenant_id=tenant_id):
            container_id = container.get("container_id")
            status = container.get("status")
            if not container_id:
                continue
            if status == "running":
                container_status_map[container_id] = "running"
            elif status:
                container_status_map[container_id] = "stopped"
    except Exception as exc:
        logger.warning(f"Failed to load container runtime status: {exc}")

    for record in mcp_records:
        if user_id is None:
            permission = PERMISSION_READ
        else:
            # The list holds granted services only, so every record has an entry in the grant map.
            permission = mcp_permission_from_grant(grants.get(record.get("mcp_id")))

        config_json = record.get("config_json")
        container_id = record.get("container_id")

        # Reuse _is_container_record so an empty config_json (e.g. `{}`) is not
        # misclassified as a container, matching the API/enable path behavior.
        is_container = _is_container_record(record)

        container_status = None
        if is_container:
            if container_id:
                container_status = container_status_map.get(container_id, "stopped")
            else:
                container_status = "stopped"

        record_dict = {
            "remote_mcp_server_name": record["mcp_name"],
            "remote_mcp_server": record["mcp_server"],
            "status": record.get("status"),
            "permission": permission,
            "mcp_id": record.get("mcp_id"),
            "container_id": container_id,
            "description": record.get("description"),
            "enabled": record.get("enabled"),
            "source": record.get("source"),
            "update_time": record.get("update_time"),
            "create_time": record.get("create_time"),
            "tags": record.get("tags") or [],
            "container_port": record.get("container_port"),
            "registry_json": record.get("registry_json"),
            "config_json": record.get("config_json"),
            "market_id": record.get("market_id"),
            "is_listed_in_repository": record.get("market_id") in shared_market_ids,
            "container_status": container_status,
            "group_ids": record.get("group_ids"),
            "ingroup_permission": record.get("ingroup_permission"),
            "shared_fields": record.get("shared_fields"),
            "ssl_verify": record.get("ssl_verify", True),
        }
        if is_need_auth:
            record_dict["authorization_token"] = record.get("authorization_token")
            record_dict["custom_headers"] = record.get("custom_headers")
        if include_author:
            record_dict["author_display_name"] = author_emails.get(mcp_created_by(record))
        mcp_records_list.append(record_dict)
    return mcp_records_list


def attach_mcp_container_permissions(
    *,
    containers: list[dict],
    tenant_id: str,
    user_id: str | None = None,
) -> list[dict]:
    """Attach permission (EDIT/READ) to each MCP container entry.

    Every container of the tenant is listed. A container whose MCP service the
    caller may edit gets ``EDIT``; a container without a service record, or
    with a service the caller cannot see or only view, gets ``READ_ONLY``.

    Args:
        containers: List of container records
        tenant_id: Tenant ID
        user_id: User ID for permission checking; ``None`` is the inventory read

    Returns:
        List of containers with permission field added
    """
    if not containers:
        return []

    records_by_container_id: dict[str, dict] = {}
    try:
        for record in get_mcp_records_by_tenant(tenant_id=tenant_id) or []:
            cid = record.get("container_id")
            if cid:
                records_by_container_id.setdefault(str(cid), record)
    except Exception as e:
        logger.warning(f"Failed to load MCP records for permission mapping: {e}")

    if user_id is None:
        return [{**container, "permission": PERMISSION_READ} for container in containers]

    records = list(records_by_container_id.values())
    try:
        user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
        grants = resolve_mcp_grants(
            records, tenant_id=tenant_id, user_id=user_id, user_role=user_role,
        )
    except Exception as e:
        # Keep listing the containers, but grant no edit right when the lookup fails.
        logger.warning(f"Failed to resolve MCP grants for container permissions: {e}")
        grants = {}

    enriched = []
    for container in containers:
        container_id = str(container.get("container_id") or "")
        record = records_by_container_id.get(container_id)
        permission = PERMISSION_READ
        if record is not None:
            permission = mcp_permission_from_grant(grants.get(record.get("mcp_id"))) or PERMISSION_READ
        enriched.append({**container, "permission": permission})

    return enriched


async def get_mcp_record_by_id(
    mcp_id: int,
    tenant_id: str,
    user_id: str | None = None,
) -> dict | None:
    """Get MCP record by ID.

    Args:
        mcp_id: MCP record ID
        tenant_id: Tenant ID
        user_id: User ID for visibility checking; when provided, records that
            the user cannot see in the list view are treated as not found

    Returns:
        Dictionary containing mcp_name, mcp_server, authorization_token, custom_headers, and ssl_verify, or None if not found
    """
    mcp_record = get_mcp_record_by_id_and_tenant(mcp_id=mcp_id, tenant_id=tenant_id)
    if not mcp_record:
        return None

    if user_id is not None:
        # Same rule as the list: a service without a grant is not found for this caller.
        user_role = get_user_role_by_tenant(user_id=user_id, tenant_id=tenant_id)
        if resolve_mcp_grant(mcp_record, user_id=user_id, user_role=user_role) is None:
            return None

    return {
        "mcp_name": mcp_record.get("mcp_name"),
        "mcp_server": mcp_record.get("mcp_server"),
        "authorization_token": mcp_record.get("authorization_token"),
        "custom_headers": mcp_record.get("custom_headers"),
        "ssl_verify": mcp_record.get("ssl_verify", True),
    }
