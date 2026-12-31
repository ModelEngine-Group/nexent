# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Jiuwen native MCP tools with Nexent managed lazy session ownership."""

import asyncio
import logging
from contextlib import nullcontext
from contextvars import ContextVar
from copy import deepcopy
from typing import Any

from mcp.shared.exceptions import McpError
from openjiuwen.core.foundation.tool.mcp.base import McpServerConfig, MCPTool, McpToolCard
from openjiuwen.core.foundation.tool.mcp.client.streamable_http_client import StreamableHttpClient

from nexent.consts.mcp_errors import (
    MCPConnectionTimeoutError,
    MCPToolResultError,
    MCPToolTimeoutError,
)
from nexent.core.agents.cores.jiuwen.mcp_arguments import MCPArgumentPresence
from nexent.core.agents.cores.jiuwen.parallel import ResourceAccess, remote_endpoint
from nexent.core.agents.mcp_citation import annotate_mcp_search_results
from nexent.core.agents.resources.mcp import ManagedMCPToolCollection
from nexent.core.agents.resources.tool_schemas import parse_mcp_tool_inputs
from nexent.core.agents.resources.tool_user_context import USER_CONTEXT_FIELDS
from nexent.core.agents.sandbox.execution_policy import check_remote_isolation
from nexent.core.agents.tool_descriptions import select_tool_description
from nexent.core.concurrency import ManagedTaskSpec
from nexent.monitor.mcp_fact import observe_mcp_tool_call, resolve_mcp_server_identity


logger = logging.getLogger(__name__)


class JiuwenMCPCollection(ManagedMCPToolCollection):
    """Reuse the lazy lifecycle ownership with native Jiuwen MCP clients.

    Tool objects are built from the DB-cached ToolConfig schemas without any
    network I/O; each server connects lazily when one of its tools is first
    invoked, and the native client is reused for the rest of the run.
    """

    def __init__(self, *, observe, emit_result=None, user_context=None, observer=None, **kwargs):
        kwargs.setdefault("tool_builder", self._build_tool)
        super().__init__(**kwargs)
        self.observe = observe
        self.emit_result = emit_result
        self.observer = observer
        self.terminal_error = None
        self.user_context = deepcopy(dict(user_context or {}))
        # Cards built from the DB cache, keyed by (server, wire name); the
        # session worker backfills live metadata onto them at first connect.
        self._cards: dict[str, dict[str, Any]] = {}

    def _build_tool(self, tool_config, call_fn):
        """Build one observed native tool from its cached ToolConfig."""
        server_key = self._resolve_server_key(tool_config)
        wire_name = self._wire_name_for(tool_config)

        def lazy_call(arguments=None):
            return self.call_tool(server_key, wire_name, arguments)

        properties = parse_mcp_tool_inputs(tool_config)
        hidden = [name for name in USER_CONTEXT_FIELDS if name in properties]
        proxy = _ManagedNativeClient(
            self, lazy_call, wire_name, hidden, tool_config.params,
            server_url=self._servers[server_key].get("url"),
        )
        card_properties = {name: spec for name, spec in properties.items() if name not in hidden}
        # The DB cache stores only inputSchema["properties"]; the required list
        # is not persisted, so the card advertises properties without it.
        input_params = {"type": "object", "properties": card_properties}
        card = McpToolCard(
            name=tool_config.name or tool_config.class_name,
            server_name=tool_config.usage or server_key,
            description=select_tool_description(tool_config, getattr(self.observer, "lang", "en")),
            input_params=input_params,
        )
        self._cards.setdefault(server_key, {})[wire_name] = card
        return _ObservedMCPTool(proxy, card, self.observe, self.emit_result, observer=self.observer)

    def wrap_tool(self, tool):
        """Native tools enforce their own deadline inside _ManagedNativeClient."""
        return tool

    async def _connect_server(self, server_key, parameters, stack):
        """Connect one server with a native Jiuwen client; return (client, live names)."""
        headers = dict(parameters.get("headers") or {})
        if parameters.get("authorization"):
            headers["Authorization"] = parameters["authorization"]
        config = McpServerConfig(
            server_name=parameters.get("name") or parameters["url"],
            server_path=parameters["url"],
            client_type=parameters["transport"],
            auth_headers=headers,
        )
        client = _ConfiguredNativeClient(config, parameters.get("httpx_client_factory"))
        # Disconnect on the worker-owned stack: MCP transports use task-bound
        # cancel scopes, so the client must close in the task that connected.
        stack.push_async_callback(client.disconnect, timeout=self.close_timeout_seconds)
        if not await client.connect(timeout=self.connect_timeout_seconds):
            raise MCPConnectionTimeoutError("Jiuwen MCP connection failed")
        cards = await client.list_tools(timeout=self.connect_timeout_seconds)
        # Verified read-only hints for the scheduler; the DB cache does not
        # persist annotations, so live discovery is the only source.
        self._live_read_only[server_key] = {
            card.name: (card.properties or {}).get("mcp_read_only") is True for card in cards
        }
        return client, {card.name for card in cards}

    def _on_session_ready(self, server_key):
        """Backfill live verified read-only hints onto the cached-schema cards.

        The eager-era scheduler batched same-server read-only tools using
        ``mcp_read_only``; cards built from the DB cache lack it until the
        first connect discovers the live annotations.
        """
        read_only = self._live_read_only.get(server_key) or {}
        for wire_name, card in self._cards.get(server_key, {}).items():
            properties = card.properties if isinstance(card.properties, dict) else {}
            properties["mcp_read_only"] = read_only.get(wire_name) is True
            card.properties = properties


class _ManagedNativeClient:
    """Lazy proxy that routes calls through the owning collection on demand."""

    def __init__(self, owner, call_fn, remote_name, hidden_fields=(), configured_arguments=None, server_url=None):
        self.owner, self._call_fn = owner, call_fn
        self.remote_name = remote_name
        self.hidden_fields = hidden_fields
        self.configured_arguments = deepcopy(dict(configured_arguments or {}))
        # Server URL bound at construction; monitoring identity resolved per call.
        self.server_url = server_url

    async def call_tool(self, tool_name, arguments):
        owner = self.owner
        if owner.cancellation_scope.cancelled:
            raise asyncio.CancelledError()
        arguments = {**arguments, **deepcopy(self.configured_arguments)}
        for name in self.hidden_fields:
            arguments[name] = owner.user_context.get(name)
        # Caller-observed monitoring window: one fact per invocation, spanning
        # the lane submission and the deadline-capped await.
        with observe_mcp_tool_call(
            resolve_mcp_server_identity(self.server_url, tool_name), tool_name
        ) as observation:
            execution = owner.manager.submit(
                "model-tool-io",
                ManagedTaskSpec(task_name="jiuwen-mcp-tool", owner=__name__, close_hook=owner.request_close),
                self._call_fn, arguments,
            )
            try:
                result = await asyncio.wait_for(
                    asyncio.wrap_future(execution.future), owner.tool_timeout_seconds
                )
            except MCPConnectionTimeoutError:
                # Lazy connect failed inside the tool call; keep the connection
                # error instead of misreporting it as the tool deadline.
                raise
            except asyncio.TimeoutError as exc:
                logger.warning("event=mcp_tool_timeout tool_name=%s timeout_seconds=%s phase=execution",
                               tool_name, owner.tool_timeout_seconds)
                owner.terminal_error = MCPToolTimeoutError("Jiuwen MCP tool deadline exceeded")
                owner.request_close()
                owner.manager.cancel(execution.execution_id, reason="MCP tool deadline exceeded", wait_timeout=0,
                                     mark_stuck_on_timeout=False)
                raise owner.terminal_error from exc
            except asyncio.CancelledError:
                owner.request_close()
                raise
            except McpError as exc:
                if exc.error.code == -32603:
                    # Attribute internal server errors only at the actual tool-call
                    # boundary. The attribution is sanitized (tool name and server
                    # URL); the raw server payload stays on __cause__, away from
                    # user-facing messages.
                    raise MCPToolResultError(tool=tool_name, server=self.server_url) from exc
                raise
            if getattr(result, "isError", False):
                # The native client returns CallToolResult unchanged, so the
                # protocol failure reaches the fact without changing the result;
                # the sanitized attribution names the tool and server.
                observation.finish(MCPToolResultError(tool=tool_name, server=self.server_url))
            return result


class _ArgumentPreservingClient:
    """Keep native validation/formatting while restoring input presence at the wire boundary."""

    def __init__(self, client, schema):
        self.client = client
        self.presence = MCPArgumentPresence(schema)
        self.inputs = ContextVar("jiuwen_mcp_inputs")

    def __getattr__(self, name):
        return getattr(self.client, name)

    async def call_tool(self, tool_name, arguments):
        return await self.client.call_tool(
            tool_name=tool_name,
            arguments=self.presence.restore(arguments, self.inputs.get()),
        )


class _ObservedMCPTool(MCPTool):
    def __init__(self, client, card, observe, emit_result, observer=None):
        super().__init__(_ArgumentPreservingClient(client, card.input_params), card)
        self._observe = observe
        self._emit_result = emit_result
        self._observer = observer

    @property
    def parallel_access(self):
        endpoint = remote_endpoint(self._mcp_client.server_url)
        if endpoint is None:
            return None
        read_only = (self.card.properties or {}).get("mcp_read_only") is True
        return ResourceAccess("remote", endpoint, write=not read_only)

    async def invoke(self, inputs, **kwargs):
        with self._observe(self.card.name, inputs) or nullcontext():
            check_remote_isolation(self._mcp_client.owner._require_remote_isolation)
            # Empty collections and explicit null are valid MCP argument values.
            # Keep native schema validation and formatting, but never erase them.
            kwargs["skip_none_value"] = False
            token = self._mcp_client.inputs.set(deepcopy(inputs))
            try:
                result = await super().invoke(inputs, **kwargs)
                self._annotate_citations(result)
                if self._emit_result:
                    self._emit_result(result)
                return result
            finally:
                self._mcp_client.inputs.reset(token)

    def _annotate_citations(self, result):
        """Annotate retrieval-shaped MCP results with citation marks.

        The smolagents core wires citation annotation through the shared tool
        creator; the native MCPTool instead wraps the raw server text as
        ``{"result": text}``, so the same citation pipeline runs here on the
        wrapped text before the result is emitted or returned. Non-retrieval
        payloads pass through unchanged and annotation failures never break
        the underlying tool call.
        """
        if self._observer is None or not isinstance(result, dict):
            return
        payload = result.get("result")
        if not isinstance(payload, str) or not payload.strip():
            return
        try:
            annotated = annotate_mcp_search_results(payload, self._observer, self.card.name)
        except Exception:
            logger.exception("Failed to annotate MCP search results for tool %s", self.card.name)
            return
        if annotated is not None:
            result["result"] = annotated


class _ConfiguredNativeClient(StreamableHttpClient):
    """Preserve Nexent transport policy while retaining native Jiuwen MCP operations."""

    def __init__(self, config, http_client_factory):
        super().__init__(config)
        self._transport = config.client_type
        self._http_client_factory = http_client_factory

    async def disconnect(self, *, timeout=None):
        """Let the session owner observe transport failures surfaced by task-group cleanup."""
        try:
            await self._exit_stack.aclose()
        finally:
            self._session = self._client = self._read = self._write = None
            self._is_disconnected = True
        return True

    async def connect(self, *, timeout):
        import httpx
        from mcp import ClientSession
        from mcp.client.sse import sse_client
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client

        options = {"headers": self._auth_headers, "timeout": timeout}
        if self._http_client_factory is not None:
            options["httpx_client_factory"] = self._http_client_factory
        if self._transport == "sse":
            self._client = sse_client(self._server_path, **options)
        else:
            factory = self._http_client_factory or create_mcp_http_client
            http_client = factory(headers=self._auth_headers, timeout=httpx.Timeout(timeout, read=300))
            await self._exit_stack.enter_async_context(http_client)
            self._client = streamable_http_client(self._server_path, http_client=http_client)
        streams = await self._exit_stack.enter_async_context(self._client)
        self._read, self._write, *_ = streams
        self._session = await self._exit_stack.enter_async_context(ClientSession(self._read, self._write))
        await self._session.initialize()
        self._is_disconnected = False
        return True

    async def list_tools(self, *, timeout):
        response = await self._session.list_tools()
        return [McpToolCard(name=tool.name, server_name=self._name, description=tool.description or "",
                            input_params=tool.inputSchema,
                            properties={"mcp_read_only": getattr(getattr(tool, "annotations", None),
                                                                 "readOnlyHint", None) is True})
                for tool in response.tools]
