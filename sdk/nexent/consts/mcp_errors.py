# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared MCP execution error types and classifiers."""

import asyncio
import json
import re
import socket
import ssl
from collections.abc import Iterator
from urllib.parse import urlparse


MCP_TOOL_TIMEOUT_TEXT = "MCP tool request timed out after"
MCP_CONNECTION_TIMEOUT_TEXT = "MCP connection timed out after"

# Cancellation/interruption signals are not service failures: they are never
# wrapped as MCP failures and never chosen as the representative leaf.
_CANCEL_EXCEPTION_TYPES = (KeyboardInterrupt, SystemExit, asyncio.CancelledError)


class MCPToolTimeoutError(TimeoutError):
    """Signal that an MCP tool request must terminate the current Agent run."""

    _nexent_mcp_timeout = True


class MCPConnectionTimeoutError(TimeoutError):
    """Signal that an MCP connection or initialization handshake timed out."""

    _nexent_mcp_connection_timeout = True


class MCPConnectionFailure(Exception):
    """Attribution carrier for one MCP server whose session setup failed.

    The original failure always travels on ``__cause__`` so classifiers and
    logs keep seeing the full exception tree.
    """

    def __init__(self, url: str, transport: str):
        self.url = url
        self.transport = transport
        super().__init__(f"MCP server {url} (transport={transport}) failed")


class MCPToolNotFoundError(Exception):
    """The configured MCP tool is absent from the server's live tool list.

    Raised lazily at first tool call when the DB-cached tool set has drifted
    from the server (for example the tool was removed or renamed); callers
    should refresh the MCP tool list. ``server`` may hold the raw URL for
    logging; user-facing rendering sanitizes it.
    """

    def __init__(self, tool: str, server: str | None = None):
        self.tool = tool
        self.server = server
        detail = f"{tool} on {server}" if server else tool
        super().__init__(
            f"MCP tool not found: {detail}. Refresh the MCP tool list and try again."
        )


class MCPToolResultError(Exception):
    """Protocol-level tool failure reported by ``CallToolResult.isError``.

    Also wraps internal JSON-RPC errors at an actual tool-call boundary.
    Tool adapters render an error result as plain content, so the failure is
    carried out-of-band from the protocol result into the monitoring fact
    without changing what the Agent receives. ``tool`` and ``server`` carry
    attribution for logging and may hold the raw server URL; message
    rendering sanitizes them to the service identity, and the raw protocol
    payload stays on ``__cause__`` and never reaches user-facing messages.
    """

    _nexent_mcp_result_error = True

    def __init__(self, *, tool: str | None = None, server: str | None = None):
        self.tool = tool
        self.server = server
        super().__init__(" ".join(part for part in (tool, server) if part))


def _is_connection_wrapper(error: BaseException) -> bool:
    return isinstance(error, MCPConnectionFailure) or (
        bool(error.args)
        and isinstance(error.args[0], str)
        and error.args[0].startswith("Couldn't connect to the MCP server")
    )


def _iter_exception_nodes(error: BaseException) -> Iterator[tuple[BaseException, bool]]:
    """Walk the tree in pre-order, keeping MCP setup context local to its branch."""
    stack = [(error, False)]
    visited: set[int] = set()
    while stack:
        current, connecting = stack.pop()
        if id(current) in visited:
            continue
        visited.add(id(current))
        connecting = connecting or _is_connection_wrapper(current)
        yield current, connecting
        if current.__cause__ is not None:
            stack.append((current.__cause__, connecting))
        elif current.__context__ is not None:
            stack.append((current.__context__, connecting))
        if isinstance(current, BaseExceptionGroup):
            stack.extend((member, connecting) for member in reversed(current.exceptions))


def _iter_exception_chain(error: BaseException) -> Iterator[BaseException]:
    for current, _ in _iter_exception_nodes(error):
        yield current


def iter_leaf_exceptions(error: BaseException) -> Iterator[BaseException]:
    """Expand the exception tree in pre-order, skipping cancellation signals
    so callers always see a real failure as the representative leaf."""
    for current in _iter_exception_chain(error):
        if not isinstance(current, _CANCEL_EXCEPTION_TYPES):
            yield current


def _is_transport_timeout(error: BaseException) -> bool:
    """Recognize transport timeouts only within a known MCP setup branch."""
    if isinstance(error, TimeoutError):
        return not getattr(error, "_nexent_mcp_timeout", False)
    try:
        import httpx
    except ImportError:
        return False
    return isinstance(error, httpx.TimeoutException) or (
        isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (408, 504)
    )


def is_mcp_connection_timeout_error(error: BaseException) -> bool:
    """Identify timeouts raised while establishing an MCP session."""
    for current, connecting in _iter_exception_nodes(error):
        if getattr(current, "_nexent_mcp_connection_timeout", False):
            return True
        if connecting and _is_transport_timeout(current):
            return True
        message = str(current).lower()
        if MCP_CONNECTION_TIMEOUT_TEXT.lower() in message:
            return True
        if "mcp session startup timed out" in message:
            return True
        if (
            "timed out while waiting for response to clientrequest" in message
            and "calltoolrequest" not in message
        ):
            return True
    return False


def is_mcp_timeout_error(error: BaseException) -> bool:
    """Identify MCP tool timeouts, including errors wrapped by code execution."""
    for current in _iter_exception_chain(error):
        if getattr(current, "_nexent_mcp_timeout", False):
            return True
        message = str(current).lower()
        if MCP_TOOL_TIMEOUT_TEXT.lower() in message:
            return True
        if (
            "timed out while waiting for response to" in message
            and ("clientrequest" in message or "calltoolrequest" in message)
        ):
            return True
    return False


def propagate_mcp_timeout(error: BaseException) -> MCPToolTimeoutError:
    """Create a non-AgentError timeout that bypasses smolagents retry handling."""
    if isinstance(error, MCPToolTimeoutError):
        return error
    return MCPToolTimeoutError(str(error))


def _mcp_sdk_error_type() -> type | None:
    """Return the mcp SDK ``McpError`` type, or None when the SDK is absent."""
    try:
        from mcp.shared.exceptions import McpError
    except ImportError:
        return None
    return McpError


def _classify_leaf_exception(leaf: BaseException, *, connecting: bool) -> str | None:
    """Map one exception node to an MCP failure category (leaf type first, message fallback)."""
    message = str(leaf).lower()
    if getattr(leaf, "_nexent_mcp_result_error", False):
        return "tool_error"
    if isinstance(leaf, MCPToolNotFoundError):
        # The lazy-call guard already knows the tool and server; classify it
        # so the friendly message names them instead of falling back.
        return "tool_not_found"
    if (
        getattr(leaf, "_nexent_mcp_timeout", False)
        or getattr(leaf, "_nexent_mcp_connection_timeout", False)
        or (connecting and _is_transport_timeout(leaf))
        or MCP_TOOL_TIMEOUT_TEXT.lower() in message
        or MCP_CONNECTION_TIMEOUT_TEXT.lower() in message
        or "mcp session startup timed out" in message
        or "timed out while waiting for response to" in message
    ):
        return "timeout"

    try:
        import httpx
    except ImportError:
        httpx = None

    if httpx is not None:
        if connecting and isinstance(leaf, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
            return "invalid_address"
        if isinstance(leaf, ConnectionRefusedError):
            return "connection_refused"
        if isinstance(leaf, socket.gaierror):
            return "dns_failure"
        if isinstance(leaf, httpx.HTTPStatusError):
            status = getattr(getattr(leaf, "response", None), "status_code", None)
            if status in (401, 403):
                return "auth_failed"
            if status == 404:
                return "bad_url"
            if status in (405, 406):
                return "transport_mismatch"
        if isinstance(leaf, (httpx.ReadError, httpx.RemoteProtocolError)):
            return "connection_dropped"

    if isinstance(leaf, ssl.SSLError):
        return "tls_error"

    mcp_error_type = _mcp_sdk_error_type()
    if mcp_error_type is not None and isinstance(leaf, mcp_error_type):
        # Streamable HTTP maps a missing endpoint and an expired session to
        # the same MCP error. There is no reliable HTTP status at this layer.
        if leaf.error.code == 32600 and leaf.error.message == "Session terminated":
            return "session_terminated"
        return "protocol_error"
    if isinstance(leaf, json.JSONDecodeError):
        return "not_mcp_endpoint"

    if any(text in message for text in ("getaddrinfo failed", "name or service not known", "eai_again", "enotfound")):
        return "dns_failure"
    if "connection refused" in message:
        return "connection_refused"
    if "401 unauthorized" in message or "403 forbidden" in message:
        return "auth_failed"
    if "404 not found" in message:
        return "bad_url"
    if "405 method not allowed" in message or "406 not acceptable" in message:
        return "transport_mismatch"
    if (
        "peer closed connection" in message
        or "incomplete message body" in message
        or "server disconnected" in message
        or "connection reset" in message
    ):
        return "connection_dropped"
    if "certificate verify failed" in message or ("ssl" in message and "certificate" in message):
        return "tls_error"
    if (
        "expecting value" in message
        or "invalid json" in message
        or "text/html" in message
        or "unexpected content-type" in message
    ):
        return "not_mcp_endpoint"
    if "protocol version" in message:
        return "protocol_error"
    if httpx is not None and isinstance(leaf, httpx.ConnectError):
        # HTTPX also wraps DNS, TLS and other socket errors in ConnectError.
        return "connect_error"
    return None


def classify_mcp_failure(error: BaseException) -> tuple[str | None, BaseException | None]:
    """Classify the root cause of a failed MCP interaction.

    Walks the whole exception tree (taskgroup members, ``__cause__`` and
    ``__context__``) and returns ``(category, representative_leaf)`` where
    category is one of tool_error / tool_not_found / connection_refused /
    dns_failure / auth_failed / bad_url / invalid_address / transport_mismatch /
    connection_dropped / tls_error / not_mcp_endpoint / protocol_error / session_terminated /
    timeout. When no category matches but
    a real (non-cancellation) leaf exists, returns ``(None, leaf)`` so callers
    can still surface the underlying cause; ``(None, None)`` means no usable
    leaf was found, e.g. a taskgroup that only carries a cancellation.
    """
    representative: BaseException | None = None
    true_leaf: BaseException | None = None
    connect_error: BaseException | None = None
    for leaf, connecting in _iter_exception_nodes(error):
        if isinstance(leaf, _CANCEL_EXCEPTION_TYPES):
            continue
        category = _classify_leaf_exception(leaf, connecting=connecting)
        if category == "connect_error":
            connect_error = leaf
            continue
        if category is not None:
            return category, leaf
        if isinstance(leaf, BaseExceptionGroup):
            continue
        if leaf.__cause__ is None and leaf.__context__ is None:
            if true_leaf is None:
                true_leaf = leaf
        elif representative is None:
            # Wrapping node: only used when the tree has no true leaf at all.
            representative = leaf
    if connect_error is not None:
        return "connection_refused", connect_error
    return None, true_leaf or representative


def find_mcp_server_url(error: BaseException) -> str | None:
    """Return the server URL attributed by :class:`MCPConnectionFailure`, if present."""
    for current in _iter_exception_chain(error):
        if isinstance(current, MCPConnectionFailure) and current.url:
            return current.url
    return None


def _clip_detail(text: object, limit: int = 200) -> str:
    """Collapse to one line and cap the length for user-facing detail fragments."""
    message = " ".join(str(text).split())
    if len(message) > limit:
        message = message[: limit - 3] + "..."
    return message


# Free-text diagnostic rendering only: a regex cannot know where a URL ends
# inside natural language, so tokens stop at whitespace/punctuation and any
# text after an embedded separator is not guaranteed to be sanitized. Paths
# that render user-facing messages parse the whole server value instead
# (see :func:`_sanitize_server_url`). URL schemes are case-insensitive
# (RFC 3986), so match any letter casing.
_URL_TOKEN = re.compile(r"(?:https?|wss?)://[^\s,，。；;！？)）\"'<>]+", re.IGNORECASE)


def _sanitize_url(url: str) -> str:
    """Reduce one URL token to scheme://host:port/path, dropping credentials.

    Raises ``ValueError`` on addresses ``urlparse`` rejects (for example an
    unterminated IPv6 literal); callers decide whether to omit the address.
    """
    parsed = urlparse(url.strip())
    host = parsed.netloc.rsplit("@", 1)[-1]
    return f"{parsed.scheme}://{host}{parsed.path}"


def _sanitize_server_url(server: str) -> str | None:
    """Sanitize one standalone server URL (the configured endpoint value).

    Parses the whole value — never a regex split — so commas inside query
    values or credentials cannot split the token and leak the remainder.
    Returns ``None`` when the address cannot be parsed safely; callers then
    omit the address instead of rendering or crashing on it.
    """
    try:
        return _sanitize_url(server)
    except ValueError:
        return None


def _sanitize_display(text: object, limit: int = 200) -> str:
    """Best-effort URL cleanup for free-text diagnostic rendering.

    The full URL stays available on the exception and in logs. Not used for
    user-facing server attribution: unparseable tokens are kept as-is here
    because this output never reaches users.
    """

    def _clean(match):
        try:
            return _sanitize_url(match.group(0))
        except ValueError:
            return match.group(0)

    return _clip_detail(_URL_TOKEN.sub(_clean, str(text)), limit)


def safe_exception_identity(leaf: BaseException) -> str:
    """Safe debugging identity for an unclassified failure: the exception type
    plus the HTTP status when one is extractable. The exception message is
    never rendered — it may embed redirect URLs, tokens or provider payloads,
    so diagnosis relies on the Runtime log which carries the full tree.
    """
    identity = type(leaf).__name__
    for current in _iter_exception_chain(leaf):
        status = getattr(getattr(current, "response", None), "status_code", None)
        if isinstance(status, int):
            return f"{identity}, HTTP {status}"
    return identity


def describe_exception_leaf(leaf: BaseException, limit: int = 300) -> str:
    """One-line ``Type: message`` description for logs and diagnostics.

    Not for user-facing MCP failure messages: unclassified failures render
    :func:`_safe_leaf_identity` instead, so no exception text reaches users.
    URLs are still sanitized as defense in depth for diagnostic sinks.
    """
    return f"{type(leaf).__name__}: {_sanitize_display(leaf, limit)}"


_MCP_FAILURE_MESSAGES: dict[str, dict[str, str]] = {
    "tool_error": {
        "zh": "MCP 工具执行失败，请检查该工具的服务日志。",
        "en": "MCP tool execution failed. Check its service logs.",
    },
    "tool_not_found": {
        "zh": "未找到配置的 MCP 工具，请刷新工具列表。",
        "en": "Configured MCP tool not found. Refresh the tool list.",
    },
    # Detail codes reported by resource diagnostics for MCP-sourced failures
    # (unclassified execution and schema validation); historical worker reads
    # resolve them through this table instead of an "unknown failure" leaf.
    "execution_error": {
        "zh": "MCP 工具执行失败，请检查该工具的服务日志。",
        "en": "MCP tool execution failed. Check its service logs.",
    },
    "invalid_arguments": {
        "zh": "MCP 工具调用参数不符合工具定义。",
        "en": "MCP tool arguments do not match the tool schema.",
    },
    "connection_dropped": {
        "zh": "MCP 服务连接中断。请检查服务运行状态与网络稳定性后重试。",
        "en": "MCP service connection was interrupted. Please check the service "
        "status and network stability, then try again.",
    },
    "tls_error": {
        "zh": "MCP 服务证书校验失败。请检查 TLS 证书配置。",
        "en": "MCP service certificate verification failed. Please check the TLS "
        "certificate configuration.",
    },
    "protocol_error": {
        "zh": "MCP 服务协议交互异常。请联系管理员核对服务端版本兼容性。",
        "en": "MCP service protocol interaction failed. Please contact the "
        "administrator to check server version compatibility.",
    },
    "invalid_address": {
        "zh": "MCP 服务地址格式无效。请检查 URL 的协议、主机名和端口。",
        "en": "The MCP service URL is invalid. Check the scheme, hostname and port.",
    },
    "session_terminated": {
        "zh": "MCP 会话已结束。请检查服务地址、路径和运行状态后重试。",
        "en": "The MCP session ended. Check the service URL, path and service status, then retry.",
    },
    "timeout": {
        "zh": "MCP 工具服务调用超时。请确认服务响应状态后重试。",
        "en": "MCP tool service call timed out. Please check the service response "
        "status and try again.",
    },
}


def _status_detail(zh: bool, status: str, server: str | None) -> str:
    """Parenthesized HTTP status, optionally naming the failing server."""
    if zh:
        return f"（{status}，{server}）" if server else f"（{status}）"
    return f"({status}, {server})" if server else f"({status})"


def _server_detail(zh: bool, server: str | None) -> str:
    """Parenthesized server reference, or an empty string when unattributed."""
    if not server:
        return ""
    return f"（{server}）" if zh else f" ({server})"


def _leaf_attribution(leaf: BaseException | None, zh: bool) -> str:
    """Sanitized ``tool, server`` attribution carried by typed MCP errors.

    Reads only the dedicated attribution fields on ``MCPToolResultError`` and
    ``MCPToolNotFoundError``; the exception message (which may wrap a raw
    protocol payload) is never used. The server value is parsed as a whole
    (commas inside query values or credentials cannot split it) and an
    unparseable address is omitted rather than rendered.
    """
    if not isinstance(leaf, (MCPToolResultError, MCPToolNotFoundError)):
        return ""
    parts = []
    if leaf.tool:
        parts.append(_clip_detail(leaf.tool))
    server = _sanitize_server_url(leaf.server) if leaf.server else None
    if server:
        parts.append(server)
    if not parts:
        return ""
    return _clip_detail("，".join(parts) if zh else ", ".join(parts))


def mcp_failure_message(
    category: str | None,
    lang: str = "en",
    *,
    server: str | None = None,
    leaf: BaseException | None = None,
) -> str:
    """Return the localized friendly message for a classified MCP failure.

    ``category`` is the classifier result; unclassified failures (None or an
    unknown code) render the fixed fallback plus the safe leaf identity —
    exception type and HTTP status, never the exception text. ``server`` is
    an optional attributed server URL, parsed as a whole and reduced to its
    service identity before any branch renders it; an address that cannot be
    parsed safely is omitted entirely. ``leaf`` feeds the ``tool_error``/
    ``tool_not_found`` attribution so the user still sees who failed;
    attribution is sanitized and never reads the protocol payload.
    """
    zh = lang == "zh"
    if server:
        # Every branch renders the server for display only; the whole value
        # is one URL, so it is parsed directly — credentials, query commas
        # and unparseable addresses are handled without regex splitting.
        server = _sanitize_server_url(server)
    if category in ("tool_error", "tool_not_found"):
        context = _leaf_attribution(leaf, zh) or (server or "")
        if context:
            if category == "tool_error":
                return (
                    f"MCP 工具执行失败（{context}），请检查该工具的服务日志。"
                    if zh
                    else f"MCP tool execution failed ({context}). Check its service logs."
                )
            return (
                f"未找到配置的 MCP 工具（{context}），请刷新工具列表。"
                if zh
                else f"Configured MCP tool not found ({context}). Refresh the tool list."
            )
        # Without attribution the plain copies come from the message table.
    if category == "connection_refused":
        if zh:
            detail = f"{server} 连接被拒绝" if server else "连接被拒绝"
            return f"MCP 工具服务连接失败（{detail}）。请确认服务已启动、地址端口正确、防火墙已放行。"
        detail = f"{server} refused the connection" if server else "the connection was refused"
        return (
            "MCP tool service connection failed "
            f"({detail}). Please verify the service is running, the address and port "
            "are correct, and the firewall allows access."
        )
    if category == "dns_failure":
        if zh:
            return f"MCP 服务地址无法解析{_server_detail(True, server)}。请检查地址拼写与 DNS 配置。"
        return f"MCP service address could not be resolved{_server_detail(False, server)}. Please check the address spelling and DNS configuration."
    if category == "auth_failed":
        if zh:
            return f"MCP 服务鉴权失败{_status_detail(True, 'HTTP 401/403', server)}。请检查该服务的 Authorization/API Key 配置。"
        return f"MCP service authentication failed {_status_detail(False, 'HTTP 401/403', server)}. Please check the service's Authorization/API Key configuration."
    if category == "bad_url":
        if zh:
            return f"MCP 服务地址无效{_status_detail(True, 'HTTP 404', server)}。请确认 URL 正确，且以 /mcp（streamable-http）或 /sse（SSE）结尾。"
        return f"MCP service address is invalid {_status_detail(False, 'HTTP 404', server)}. Please confirm the URL is correct and ends with /mcp (streamable-http) or /sse (SSE)."
    if category == "transport_mismatch":
        if zh:
            return f"MCP 传输类型不匹配{_status_detail(True, 'HTTP 406', server)}。请核对 URL 结尾与服务端支持的传输类型。"
        return f"MCP transport type mismatch {_status_detail(False, 'HTTP 406', server)}. Please check the URL ending against the transports the server supports."
    if category == "not_mcp_endpoint":
        if zh:
            return f"目标地址不是 MCP 服务端点{_server_detail(True, server)}。请核对服务地址与路径。"
        return f"The target address is not an MCP service endpoint{_server_detail(False, server)}. Please verify the service address and path."
    message = _MCP_FAILURE_MESSAGES.get(category, {}).get("zh" if zh else "en")
    if message is not None:
        return message
    # Unclassified failure: keep the fixed copy and attach only the safe
    # identity (exception type, HTTP status). The leaf message may embed
    # redirect URLs, tokens or provider payloads and never reaches users;
    # the Runtime log keeps the full tree for diagnosis.
    identity = safe_exception_identity(leaf) if leaf is not None else None
    if identity:
        if zh:
            return f"MCP 工具服务调用失败（{identity}）。请联系管理员并提供报错时间点。"
        return f"MCP tool service call failed ({identity}). Please contact the administrator and provide the time of the error."
    if zh:
        return "MCP 工具服务调用失败。请联系管理员并提供报错时间点。"
    return "MCP tool service call failed. Please contact the administrator and provide the time of the error."
