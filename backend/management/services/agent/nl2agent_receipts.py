# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Serialize server-owned tool receipts for MCP and signed AgentOS callbacks."""
from functools import wraps
from fastmcp.tools.tool import ToolResult
from management.services.agent import nl2agent_tools as tools
from infrastructure.nl2agent_receipt import extract_nl2agent_receipt
from infrastructure.nl2agent_tool_config import (
    NL2AGENT_RUN_ID_HEADER, NL2AGENT_CONVERSATION_ID_HEADER,
)

def attach_receipt(tool, *, card: bool = False, headers_provider=None):
    """Keep legacy tool functions compatible while publishing trusted MCP metadata."""

    @wraps(tool)
    async def wrapped(*args, **kwargs):
        output = await tool(*args, **kwargs)
        if isinstance(output, ToolResult):
            return output
        if not isinstance(output, str):
            return output
        try:
            headers = headers_provider() if headers_provider is not None else tools.tool_headers()
        except RuntimeError:
            return output
        converted = extract_nl2agent_receipt(
            output, headers.get(NL2AGENT_RUN_ID_HEADER, ""),
            headers.get(NL2AGENT_CONVERSATION_ID_HEADER, ""), card=card,
        )
        if converted is None:
            return output
        content, meta = converted
        return ToolResult(content=content, meta=meta)

    return wrapped
