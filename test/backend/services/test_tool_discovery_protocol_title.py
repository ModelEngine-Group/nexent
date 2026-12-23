# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MCP scan captures protocol titles as display names without touching model text."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest


class FakeClient:
    def __init__(self, tools):
        self._tools = tools

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def list_tools(self):
        return self._tools


def _tool(title=None, ann_title=None):
    annotations = SimpleNamespace(title=ann_title) if ann_title is not None else None
    return SimpleNamespace(
        name="tool",
        description="model description",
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
    # Import lazily so sibling suites bind discovery's transport stubs first.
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


@pytest.mark.parametrize("ann_title,title,expected", [
    ("Annotation", "Plain", "Annotation"),
    (None, "Plain", "Plain"),
    (None, None, None),
    ("   ", "Plain", "Plain"),
    ("Annotation", None, "Annotation"),
])
async def test_protocol_title_precedence(scan_with, ann_title, title, expected):
    scan_with([_tool(title=title, ann_title=ann_title)])
    tools = await _scan()
    assert tools[0].protocol_title == expected
    # Model-facing description is never replaced by the protocol title.
    assert tools[0].description == "model description"


async def test_no_title_fields_yields_none(scan_with):
    scan_with([_tool()])
    tools = await _scan()
    assert tools[0].protocol_title is None
