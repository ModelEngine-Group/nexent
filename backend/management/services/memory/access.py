# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorization for automatic memory operations."""

from contracts.constants.constants import (
    DISABLE_AGENT_ID_KEY,
    DISABLE_USERAGENT_ID_KEY,
    DREAMING_SWITCH_KEY,
    MEMORY_SWITCH_KEY,
)
from contracts.errors.exceptions import AgentNotFoundError
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from infrastructure.rdb.agent_snapshot_records import query_current_version_no
from contracts.access.roles import has_any_role, roles_from_record
from permission.authorization.rbac import has_permission
from infrastructure.rdb.membership import get_user_tenant_by_user_id
from management.db.configuration.tenant import get_single_config_info, upsert_single_tenant_setting
from management.services.configuration.user.memory import get_user_configs

TENANT_MEMORY_SWITCH_KEY = "TENANT_MEMORY_SWITCH"


def tenant_memory_enabled(tenant_id: str) -> bool:
    setting = get_single_config_info(tenant_id, TENANT_MEMORY_SWITCH_KEY)
    return not setting or setting.get("config_value") == "Y"


def memory_allowed_for_config(config: dict, agent_id: str | int) -> bool:
    return config[MEMORY_SWITCH_KEY] == "Y" and all(
        str(agent_id) not in config.get(key, ())
        for key in (DISABLE_AGENT_ID_KEY, DISABLE_USERAGENT_ID_KEY)
    )


def dreaming_allowed(tenant_id: str, user_id: str) -> bool:
    config = get_user_configs(user_id)
    return (
        config[MEMORY_SWITCH_KEY] == "Y"
        and config[DREAMING_SWITCH_KEY] == "Y"
        and tenant_memory_enabled(tenant_id)
    )


def source_agent_allows_memory(tenant_id: str, agent_id: str | int, version_no: int | None = None) -> bool:
    try:
        numeric_id = int(agent_id)
        if version_no is None:
            version_no = query_current_version_no(numeric_id, tenant_id) or 0
        info = search_agent_info_by_agent_id(numeric_id, tenant_id, version_no)
    except (ValueError, TypeError, AgentNotFoundError):
        return False
    return info.get("enable_memory") is not False


def can_write_automatic_memory(
    tenant_id: str, user_id: str, agent_id: str | int, version_no: int | None = None,
) -> bool:
    """Return policy decisions; let callers handle configuration read failures."""
    return (
        memory_allowed_for_config(get_user_configs(user_id), agent_id)
        and tenant_memory_enabled(tenant_id)
        and source_agent_allows_memory(tenant_id, agent_id, version_no)
    )


def can_manage_tenant_memory(user_id: str) -> bool:
    roles = roles_from_record(get_user_tenant_by_user_id(user_id) or {})
    return has_any_role(roles, {"ADMIN"})


def tenant_memory_settings(user_id: str, tenant_id: str) -> dict[str, bool]:
    return {"enabled": tenant_memory_enabled(tenant_id), "can_edit": can_manage_tenant_memory(user_id)}


def update_tenant_memory(user_id: str, tenant_id: str, roles, enabled: bool) -> bool:
    if not has_any_role(roles, {"ADMIN"}):
        return False
    upsert_single_tenant_setting(tenant_id, TENANT_MEMORY_SWITCH_KEY, "Y" if enabled else "N", user_id)
    return True


def holds_tenant_memory_point(user_id: str, action: str) -> bool:
    """Whether the caller's roles hold the mem.tenant action grant."""
    roles = roles_from_record(get_user_tenant_by_user_id(user_id) or {})
    return has_permission(roles, f"mem.tenant:{action}")


def set_tenant_memory_switch(tenant_id: str, enabled: bool, user_id: str) -> None:
    """Persist the tenant memory switch; callers authorize beforehand."""
    upsert_single_tenant_setting(
        tenant_id, TENANT_MEMORY_SWITCH_KEY, "Y" if enabled else "N", user_id,
    )
