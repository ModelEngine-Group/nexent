# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve the resource policy shared by Management and Runtime."""

from dataclasses import dataclass

from contracts.errors.exceptions import ResourceBindingError
from contracts.resource_denylist import GlobalDenylist, TenantDenylist

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.resource_denylist import blocked_mcp_tool_ids, policy_values


@dataclass(frozen=True)
class ToolDenylist:
    tool_names: frozenset[str]
    resource_refs: frozenset[str]
    global_resources: frozenset[str] = frozenset()
    mcp_tool_ids: frozenset[int] = frozenset()

    def blocks(self, name: str | None, tool_id: int | None = None) -> bool:
        return name in self.tool_names or f"tool:{tool_id}" in self.resource_refs or tool_id in self.mcp_tool_ids

    def blocks_skill(self, name: str | None, skill_id: int | None = None) -> bool:
        return f"skill:{name}" in self.global_resources or f"skill:{skill_id}" in self.resource_refs

    def blocks_mcp(self, name: str | None) -> bool:
        return f"mcp:{name}" in self.global_resources


def load_tool_denylist(
    tenant_id, *, session=None, sessions=get_db_session, read_policy=policy_values, blocked_tool_ids=blocked_mcp_tool_ids,
):
    with (sessions() if session is None else sessions(session)) as db:
        global_value, tenant_value = read_policy(db, tenant_id)
        global_policy = GlobalDenylist.model_validate(global_value or {})
        refs = TenantDenylist.model_validate_json(tenant_value).resource_refs if tenant_value is not None else []
        mcp_names = {ref.split(":", 1)[1] for ref in global_policy.resource_refs if ref.startswith("mcp:")}
        mcp_ids = {int(ref.split(":", 1)[1]) for ref in refs if ref.startswith("mcp:")}
        tool_ids = blocked_tool_ids(db, tenant_id, mcp_names, mcp_ids) if mcp_names or mcp_ids else set()
    return ToolDenylist(frozenset(global_policy.tool_names), frozenset(refs),
                        frozenset(global_policy.resource_refs), frozenset(tool_ids))


def require_tool_allowed(tenant_id, name, tool_id, *, session=None):
    if load_tool_denylist(tenant_id, session=session).blocks(name, tool_id):
        raise ResourceBindingError("resource_blocked")


def require_skill_allowed(tenant_id, name, skill_id, *, session=None):
    if load_tool_denylist(tenant_id, session=session).blocks_skill(name, skill_id):
        raise ResourceBindingError("resource_blocked")
