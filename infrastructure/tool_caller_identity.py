# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Resolve authenticated caller identity for tool-side authorization."""

import logging
from typing import Any

from contracts.constants.constants import TENANT_NAME
from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser, UserTenant
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.tenant_config_record import TenantConfig
from nexent.core.agents.contracts.config import AgentConfig

logger = logging.getLogger(__name__)


def agent_tree_needs_user_context(agent_config: AgentConfig) -> bool:
    """Return whether an agent tree can forward caller identity externally."""
    if not all(
        hasattr(agent_config, field)
        for field in ("tools", "external_a2a_agents", "worker_agents")
    ):
        return False
    return (
        any(tool.source == "mcp" for tool in agent_config.tools)
        or bool(agent_config.external_a2a_agents)
        or any(
            agent_tree_needs_user_context(sub_agent)
            for sub_agent in agent_config.worker_agents
        )
    )


def _read_tenant_name(tenant_id: str) -> str | None:
    with get_db_session() as session:
        row = session.query(TenantConfig.config_value).filter(
            TenantConfig.tenant_id == tenant_id,
            TenantConfig.config_key == TENANT_NAME,
            TenantConfig.delete_flag == "N",
        ).first()
        return row[0] if row else None


def _read_user_email(user_id: str, tenant_id: str) -> str | None:
    with get_db_session() as session:
        row = session.query(UserTenant.user_email).filter(
            UserTenant.user_id == user_id,
            UserTenant.tenant_id == tenant_id,
            UserTenant.delete_flag == "N",
        ).first()
        return row[0] if row else None


def _read_group_names(user_id: str, tenant_id: str) -> list[str]:
    with get_db_session() as session:
        rows = session.query(TenantGroupInfo.group_id, TenantGroupInfo.group_name).join(
            TenantGroupUser, TenantGroupInfo.group_id == TenantGroupUser.group_id,
        ).filter(
            TenantGroupUser.user_id == user_id,
            TenantGroupUser.delete_flag == "N",
            TenantGroupInfo.tenant_id == tenant_id,
            TenantGroupInfo.delete_flag == "N",
        ).distinct().all()
        return [str(row.group_name) for row in rows if row.group_name]


def build_tool_user_context(user_id: str, tenant_id: str) -> dict[str, Any]:
    """Build a tenant-scoped identity snapshot without blocking a run on lookup errors."""
    user_context: dict[str, Any] = {
        "tenant_id": str(tenant_id or ""),
        "tenant_name": "",
        "user_id": str(user_id or ""),
        "user_name": "",
        "user_account": "",
        "user_groups": [],
    }

    try:
        user_context["tenant_name"] = str(_read_tenant_name(tenant_id) or "")
    except Exception as exc:  # noqa: BLE001
        logger.warning("tool user context: tenant name lookup failed: %s", exc)

    try:
        user_email = str(_read_user_email(user_id, tenant_id) or "")
        user_context["user_name"] = user_email
        user_context["user_account"] = user_email
    except Exception as exc:  # noqa: BLE001
        logger.warning("tool user context: user email lookup failed: %s", exc)

    try:
        user_context["user_groups"] = _read_group_names(user_id, tenant_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tool user context: user groups lookup failed: %s", exc)

    return user_context


def resolve_tool_user_context(
    agent_config: AgentConfig,
    user_id: str,
    tenant_id: str,
) -> dict[str, Any] | None:
    """Resolve caller identity only when an MCP or external A2A path can use it."""
    if not agent_tree_needs_user_context(agent_config):
        return None
    return build_tool_user_context(user_id, tenant_id)
