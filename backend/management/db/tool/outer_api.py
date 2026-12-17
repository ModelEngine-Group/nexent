# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Database access layer for outer API services (OpenAPI to MCP conversion).
Stores one record per MCP service instead of per tool.
"""

import logging
from typing import Dict, List, Optional, Any

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import filter_property, as_dict
from management.db.tool.models import OuterApiService


logger = logging.getLogger("outer_api_tool_db")


def create_openapi_service(
    service_name: str,
    openapi_json: Dict[str, Any],
    server_url: str,
    tenant_id: str,
    user_id: str,
    description: str = None,
    headers_template: Dict[str, Any] = None,
) -> Dict[str, Any]:
    """
    Create a new OpenAPI service record.

    Args:
        service_name: MCP service name
        openapi_json: Complete OpenAPI JSON specification
        server_url: Base URL of the REST API server
        tenant_id: Tenant ID
        user_id: User ID for audit
        description: Optional service description
        headers_template: Optional default headers template

    Returns:
        Created service dictionary
    """
    service_dict = {
        "mcp_service_name": service_name,
        "openapi_json": openapi_json,
        "server_url": server_url,
        "tenant_id": tenant_id,
        "created_by": user_id,
        "updated_by": user_id,
        "is_available": True,
    }
    if description:
        service_dict["description"] = description
    if headers_template:
        service_dict["headers_template"] = headers_template

    with get_db_session() as session:
        new_service = OuterApiService(**filter_property(service_dict, OuterApiService))
        session.add(new_service)
        session.flush()
        return as_dict(new_service)


def upsert_openapi_service(
    service_name: str,
    openapi_json: Dict[str, Any],
    server_url: str,
    tenant_id: str,
    user_id: str,
    description: str = None,
    headers_template: Dict[str, Any] = None,
) -> Dict[str, Any]:
    """
    Create or update an OpenAPI service record.

    Args:
        service_name: MCP service name
        openapi_json: Complete OpenAPI JSON specification
        server_url: Base URL of the REST API server
        tenant_id: Tenant ID
        user_id: User ID for audit
        description: Optional service description
        headers_template: Optional default headers template

    Returns:
        Service dictionary (created or updated)
    """
    service_dict = {
        "mcp_service_name": service_name,
        "openapi_json": openapi_json,
        "server_url": server_url,
        "tenant_id": tenant_id,
        "updated_by": user_id,
        "is_available": True,
    }
    if description:
        service_dict["description"] = description
    if headers_template:
        service_dict["headers_template"] = headers_template

    with get_db_session() as session:
        existing = (
            session.query(OuterApiService)
            .filter(
                OuterApiService.tenant_id == tenant_id,
                OuterApiService.mcp_service_name == service_name,
                OuterApiService.delete_flag != "Y",
            )
            .first()
        )

        if existing:
            for key, value in service_dict.items():
                if hasattr(existing, key):
                    setattr(existing, key, value)
            session.flush()
            return as_dict(existing)
        else:
            service_dict["created_by"] = user_id
            new_service = OuterApiService(**filter_property(service_dict, OuterApiService))
            session.add(new_service)
            session.flush()
            return as_dict(new_service)


def query_services_by_tenant(tenant_id: str) -> List[Dict[str, Any]]:
    """
    Query all OpenAPI services for a tenant.

    Args:
        tenant_id: Tenant ID

    Returns:
        List of service dictionaries
    """
    with get_db_session() as session:
        services = (
            session.query(OuterApiService)
            .filter(OuterApiService.tenant_id == tenant_id, OuterApiService.delete_flag != "Y")
            .all()
        )
        return [as_dict(svc) for svc in services]


def query_available_services(tenant_id: str) -> List[Dict[str, Any]]:
    """
    Query all available OpenAPI services for a tenant.

    Args:
        tenant_id: Tenant ID

    Returns:
        List of available service dictionaries
    """
    with get_db_session() as session:
        services = (
            session.query(OuterApiService)
            .filter(
                OuterApiService.tenant_id == tenant_id,
                OuterApiService.delete_flag != "Y",
                OuterApiService.is_available == True,
            )
            .all()
        )
        return [as_dict(svc) for svc in services]


def query_service_by_name(service_name: str, tenant_id: str) -> Optional[Dict[str, Any]]:
    """
    Query OpenAPI service by service name.

    Args:
        service_name: MCP service name
        tenant_id: Tenant ID

    Returns:
        Service dictionary or None
    """
    with get_db_session() as session:
        service = (
            session.query(OuterApiService)
            .filter(
                OuterApiService.mcp_service_name == service_name,
                OuterApiService.tenant_id == tenant_id,
                OuterApiService.delete_flag != "Y",
            )
            .first()
        )
        return as_dict(service) if service else None


def query_service_by_id(service_id: int, tenant_id: str) -> Optional[Dict[str, Any]]:
    """
    Query OpenAPI service by ID.

    Args:
        service_id: Service ID
        tenant_id: Tenant ID

    Returns:
        Service dictionary or None
    """
    with get_db_session() as session:
        service = (
            session.query(OuterApiService)
            .filter(
                OuterApiService.id == service_id,
                OuterApiService.tenant_id == tenant_id,
                OuterApiService.delete_flag != "Y",
            )
            .first()
        )
        return as_dict(service) if service else None


def update_service(
    service_name: str, service_data: Dict[str, Any], tenant_id: str, user_id: str
) -> Optional[Dict[str, Any]]:
    """
    Update an OpenAPI service record.

    Args:
        service_name: MCP service name
        service_data: Dictionary containing updated service information
        tenant_id: Tenant ID
        user_id: User ID for audit

    Returns:
        Updated service dictionary or None if not found
    """
    service_dict = service_data.copy()
    service_dict["updated_by"] = user_id

    with get_db_session() as session:
        service = (
            session.query(OuterApiService)
            .filter(
                OuterApiService.mcp_service_name == service_name,
                OuterApiService.tenant_id == tenant_id,
                OuterApiService.delete_flag != "Y",
            )
            .first()
        )

        if not service:
            return None

        for key, value in service_dict.items():
            if hasattr(service, key):
                setattr(service, key, value)

        session.flush()
        return as_dict(service)


def delete_service(service_name: str, tenant_id: str, user_id: str) -> bool:
    """
    Soft delete an OpenAPI service record.

    Args:
        service_name: MCP service name
        tenant_id: Tenant ID
        user_id: User ID for audit

    Returns:
        True if deleted, False if not found
    """
    with get_db_session() as session:
        service = (
            session.query(OuterApiService)
            .filter(
                OuterApiService.mcp_service_name == service_name,
                OuterApiService.tenant_id == tenant_id,
                OuterApiService.delete_flag != "Y",
            )
            .first()
        )

        if not service:
            return False

        service.delete_flag = "Y"
        service.updated_by = user_id
        return True


def delete_service_by_id(service_id: int, tenant_id: str, user_id: str) -> bool:
    """
    Soft delete an OpenAPI service by ID.

    Args:
        service_id: Service ID
        tenant_id: Tenant ID
        user_id: User ID for audit

    Returns:
        True if deleted, False if not found
    """
    with get_db_session() as session:
        service = (
            session.query(OuterApiService)
            .filter(
                OuterApiService.id == service_id,
                OuterApiService.tenant_id == tenant_id,
                OuterApiService.delete_flag != "Y",
            )
            .first()
        )

        if not service:
            return False

        service.delete_flag = "Y"
        service.updated_by = user_id
        return True


def delete_all_services(tenant_id: str, user_id: str) -> int:
    """
    Soft delete all OpenAPI services for a tenant.

    Args:
        tenant_id: Tenant ID
        user_id: User ID for audit

    Returns:
        Number of deleted services
    """
    with get_db_session() as session:
        count = (
            session.query(OuterApiService)
            .filter(OuterApiService.tenant_id == tenant_id, OuterApiService.delete_flag != "Y")
            .update({OuterApiService.delete_flag: "Y", OuterApiService.updated_by: user_id})
        )
        return count


# Backward compatibility aliases
def query_available_openapi_services(tenant_id: str) -> List[Dict[str, Any]]:
    """Alias for query_available_services."""
    return query_available_services(tenant_id)


def query_openapi_services_by_tenant(tenant_id: str) -> List[Dict[str, Any]]:
    """Alias for query_services_by_tenant."""
    return query_services_by_tenant(tenant_id)


def delete_openapi_service(service_name: str, tenant_id: str, user_id: str) -> bool:
    """Alias for delete_service."""
    return delete_service(service_name, tenant_id, user_id)


def create_openapi_service_with_tools(
    service_name: str,
    openapi_json: Dict[str, Any],
    server_url: str,
    tenant_id: str,
    user_id: str,
    service_description: str = None,
) -> Dict[str, Any]:
    """Alias for create_openapi_service."""
    return create_openapi_service(
        service_name=service_name,
        openapi_json=openapi_json,
        server_url=server_url,
        tenant_id=tenant_id,
        user_id=user_id,
        description=service_description,
    )


def sync_openapi_service(
    service_name: str,
    openapi_json: Dict[str, Any],
    server_url: str,
    tools_data: List[Dict[str, Any]],
    tenant_id: str,
    user_id: str,
    service_description: str = None,
) -> Dict[str, Any]:
    """Alias for upsert_openapi_service (tools_data is ignored)."""
    logger.warning("sync_openapi_service: tools_data parameter is deprecated, tools are now derived from openapi_json")
    return upsert_openapi_service(
        service_name=service_name,
        openapi_json=openapi_json,
        server_url=server_url,
        tenant_id=tenant_id,
        user_id=user_id,
        description=service_description,
    )


