# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MCP scan keeps protocol descriptions raw and no longer captures titles."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from contracts.agent.tool import ToolInfo


class FakeClient:
    def __init__(self, tools):
        self._tools = tools

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def list_tools(self):
        return self._tools


def _tool(description="model description", title=None, ann_title=None):
    annotations = SimpleNamespace(title=ann_title) if ann_title is not None else None
    return SimpleNamespace(
        name="tool",
        description=description,
        inputSchema={"type": "object", "properties": {}},
        meta=None,
        title=title,
        annotations=annotations,
    )


class _FakeJsonref:
    @staticmethod
    def replace_refs(schema, proxies=False):
        return schema


@pytest.fixture
def scan_with(monkeypatch):
    from management.services.tool import discovery

    monkeypatch.setattr(
        discovery, "get_config_snapshot",
        lambda: {"MCP_REQUEST_TIMEOUT_SECONDS": 5, "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS": 5},
    )
    monkeypatch.setattr(discovery, "_create_mcp_transport", lambda *a, **k: Mock())
    monkeypatch.setattr(discovery, "jsonref", _FakeJsonref)

    def setup(tools):
        monkeypatch.setattr(discovery, "Client", lambda **k: FakeClient(tools))

    return setup


async def _scan():
    from management.services.tool import discovery

    return await discovery.get_tool_from_remote_mcp_server(
        mcp_server_name="svc",
        remote_mcp_server="https://remote.example.test/mcp",
        tenant_id=None,
        authorization_token="tok",
        custom_headers={},
        ssl_verify=True,
    )


@pytest.mark.parametrize(("description", "title", "ann_title"), [
    ("Search documents", "Annotation title", "Plain title"),
    ("检索文档", None, "Annotation title"),
    ("", None, None),
])
async def test_scan_keeps_raw_protocol_description_without_title(scan_with, description, title, ann_title):
    scan_with([_tool(description=description, title=title, ann_title=ann_title)])

    tools = await _scan()

    assert tools[0].description == description
    assert tools[0].origin_name == "tool"
    assert "protocol_title" not in ToolInfo.model_fields
