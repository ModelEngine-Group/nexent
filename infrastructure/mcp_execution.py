# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Rebuild pinned MCP tool and connection configuration from authorized records."""

import ast
import hmac
import json
from urllib.parse import quote, urljoin

from contracts.constants import environment
from contracts.errors.exceptions import UnknownMCPArgumentOverrideError
from infrastructure.monitoring.contracts import LOCAL_MCP_NAME
from nexent.core.agents.contracts.config import ToolConfig

MCP_ARGUMENT_OVERRIDES = "agentos_mcp_argument_overrides"


def get_tenant_local_mcp_server(tenant_id: str) -> str:
    """Return the tenant-scoped SSE endpoint for built-in/API-converted tools."""
    if not tenant_id:
        raise ValueError("tenant_id is required for the local MCP endpoint")
    return urljoin(
        environment.LOCAL_MCP_SERVER.rstrip("/") + "/",
        f"mcp/{quote(str(tenant_id), safe='')}/sse",
    )


def build_mcp_tool(row: dict) -> ToolConfig:
    configured = row["instance_params"] or {}
    parameters = {
        param["name"]: configured[param["name"]] if configured.get(param["name"]) is not None else param.get("default")
        for param in row["params"]
    }
    return ToolConfig(
        class_name=row["class_name"], name=row["name"], description=row["description"],
        inputs=row["inputs"], output_type=row["output_type"], params=parameters, source="mcp", usage=row["usage"],
    )


def _declared_mcp_inputs(inputs: str | None) -> set[str]:
    if not inputs:
        return set()
    try:
        parsed = json.loads(inputs)
    except json.JSONDecodeError:
        # Existing discovery records may contain a Python dictionary representation.
        try:
            parsed = ast.literal_eval(inputs)
        except (SyntaxError, ValueError):
            return set()
    return set(parsed) if isinstance(parsed, dict) else set()


def apply_mcp_argument_overrides(tool: ToolConfig, overrides: dict | None) -> ToolConfig:
    """Apply explicit request arguments without changing the persisted binding."""
    if not overrides:
        return tool
    allowed = tool.params.keys() | _declared_mcp_inputs(tool.inputs)
    if overrides.keys() - allowed:
        raise UnknownMCPArgumentOverrideError("Unknown MCP argument override")
    return tool.model_copy(update={"params": {**tool.params, **overrides}})


def select_mcp_server(records: list[dict], usage: str, tenant_id: str) -> tuple[int | None, dict]:
    local_url = get_tenant_local_mcp_server(tenant_id) if environment.LOCAL_MCP_SERVER else None
    if usage == LOCAL_MCP_NAME:
        if local_url is None:
            raise LookupError("Local MCP server is not configured")
        server_id, url = None, local_url
        headers = {"X-Tenant-ID": tenant_id, "X-Nexent-Internal-Token": environment.NEXENT_MCP_INTERNAL_TOKEN}
    else:
        matches = [record for record in records if record["mcp_name"] == usage]
        if len(matches) != 1 or matches[0]["enabled"] is False:
            raise LookupError("MCP server is not available")
        record = matches[0]
        server_id, url = record["mcp_id"], record["mcp_server"]
        headers = {"Authorization": record["authorization_token"]} if record["authorization_token"] else {}
        if isinstance(record["custom_headers"], dict):
            headers.update(record["custom_headers"])

    # Safety invariant: one pinned MCP execution binding must map to exactly
    # one endpoint. Each failure mode raises its own self-describing error so
    # logs can pinpoint the offending registration; the ValueError contract
    # (snapshot "resource" stage, "contract" category) is unchanged. Server
    # URLs (and their query parameters) are deliberately kept out of the
    # messages: name and id are enough to locate the registration, and the
    # Runtime re-resolves prepared runs through this same guard, so messages
    # end up verbatim in run-failure logs.
    if not url:
        raise ValueError(f"MCP server {usage!r} is registered without a server URL")
    if server_id is not None and url == local_url:
        raise ValueError(
            f"MCP server {usage!r} points at the local MCP endpoint; "
            "third-party registrations must use their own URL"
        )
    for record in records:
        if record["mcp_server"] == url and record["mcp_id"] != server_id:
            raise ValueError(
                f"Ambiguous MCP endpoint: record {record['mcp_name']!r} "
                f"(id {record['mcp_id']}) duplicates the binding for {usage!r}; "
                "remove the duplicate registration"
            )
    host = {"url": url, "transport": "sse" if url.endswith("/sse") else "streamable-http"}
    if headers:
        host["headers"] = headers
    return server_id, host


def mcp_binding_identity(row: dict) -> int | list[int | str]:
    if "workbench_skill_ids" in row:
        return ["workbench", row["tool_id"], *row["workbench_skill_ids"]]
    if "skill_instance_ids" in row:
        return [row["tool_id"], *row["skill_instance_ids"]]
    return row["tool_instance_id"]


def mcp_execution_revision(tenant_id: str, agent_id: int, version_no: int, binding_identity: int | list[int | str],
                           tool: ToolConfig, origin_name: str, server_id: int | None, host: dict) -> str:
    if not environment.JWT_SECRET:
        raise ValueError("AgentOS signing is not configured")
    key = hmac.digest(environment.JWT_SECRET.encode(), b"nexent/agentos/mcp-execution/v1", "sha256")
    values = [tenant_id, agent_id, version_no, binding_identity, tool.model_dump(mode="json"), origin_name, server_id, host]
    payload = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.digest(key, payload, "sha256").hex()
