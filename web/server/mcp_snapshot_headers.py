# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate Northbound transport-only headers against the compiled MCP tree."""

from agentos.protocol import MCPExecutionBinding, SkillDerivedMCPBinding

from tools.snapshot.mcp import LOCAL_MCP_NAME, select_mcp_server
from web.server.mcp_header_passthrough import (
    extract_passthrough_headers,
    validate_mcp_header_passthrough,
)
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from infrastructure.rdb.mcp_execution_records import read_mcp_execution_servers


def prepare_bound_mcp_header_metadata(metadata, resource, tenant_id):
    """Check Northbound routes against the servers in the compiled resource tree."""
    mode, headers = extract_passthrough_headers(metadata)
    if mode is None or not headers:
        return None

    server_ids = set()
    pending = [resource]
    while pending:
        agent = pending.pop()
        pending.extend(agent.subagents)
        for binding in agent.tools:
            if binding.tool_id == "mcp":
                schema = MCPExecutionBinding if binding.version == "1" else SkillDerivedMCPBinding
                server_ids.add(schema.model_validate(binding.parameters).server_id)
    if mode == "by_server":
        servers = read_mcp_execution_servers(tenant_id) if server_ids else []
        usage_by_id = {row["mcp_id"]: row["mcp_name"] for row in servers}
        usage_by_id[None] = LOCAL_MCP_NAME
        hosts = []
        for server_id in server_ids:
            if server_id in usage_by_id:
                try:
                    _, host = select_mcp_server(
                        servers, usage_by_id[server_id], tenant_id, bound_server_ids=server_ids,
                    )
                except LookupError:
                    continue
                hosts.append(host)
        validate_mcp_header_passthrough(metadata, hosts)

    if not server_ids:
        return None
    agent = search_agent_info_by_agent_id(resource.agent_id, tenant_id, resource.version_no) or {}
    if not agent.get("allow_mcp_header_passthrough", False):
        return None
    key = "_mcp_headers_by_server" if mode == "by_server" else "_mcp_headers"
    return {key: headers}
