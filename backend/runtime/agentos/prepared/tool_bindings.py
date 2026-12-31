# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from nexent.core.agents.contracts.config import ToolConfig

from tools.snapshot.portable import compile_portable_tool_records
from tools.snapshot.bindings import merge_runtime_tool_records
from infrastructure.rdb.agent_tool_records import (
    read_agent_tools,
    read_tool_definitions,
)
from infrastructure.rdb.skill_execution_records import read_tool_skill_pairs


from permission.authorization.tool_access import load_tool_denylist


def read_runtime_tool_records(agent_id: int, tenant_id: str, version_no: int = 0) -> list[dict]:
    pairs = read_tool_skill_pairs(agent_id, version_no, tenant_id)
    policy = load_tool_denylist(tenant_id) if any(instance.get("uses_shared_tool_config") for instance, _ in pairs) else None
    return merge_runtime_tool_records(
        read_agent_tools(agent_id, tenant_id, version_no=version_no), pairs, read_tool_definitions, shared_policy=policy,
    )


def prepare_bound_portable_tools(
    agent_id: int, version_no: int, *, tenant_id: str, user_id: str,
    agent_name: str | None, language: str,
) -> list[ToolConfig]:
    """Read and compile the enabled bindings for a native Agent version."""
    return compile_portable_tool_records(
        read_runtime_tool_records(agent_id, tenant_id, version_no),
        agent_id=agent_id, version_no=version_no, tenant_id=tenant_id, user_id=user_id,
        agent_name=agent_name, language=language,
    )
