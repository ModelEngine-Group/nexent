# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Map remote MCP failures to safe messages consumed by the UI."""

import json
import re
import socket
from functools import partial

import httpx

from nexent.consts.mcp_errors import iter_leaf_exceptions


_FAILED = "MCP connection failed"
_TIMEOUT = "MCP connection timeout"
_INVALID = "MCP invalid address"
_UNREACHABLE = "MCP address unreachable"
_REFUSED = "MCP connection refused"
_AUTH = "MCP authentication failed"
_ENDPOINT = "MCP endpoint not found"
_PROTOCOL = "MCP protocol or endpoint invalid"
OPENAPI_REGISTRATION_UNAVAILABLE = "Could not confirm OpenAPI service registration"

_HTTP_ERRORS = {
    401: _AUTH, 403: _AUTH, 404: _ENDPOINT, 405: _PROTOCOL,
    406: _PROTOCOL, 408: _TIMEOUT, 415: _PROTOCOL, 504: _TIMEOUT,
}

# Some transports wrap the underlying error as plain text. Never return that text.
_MESSAGES = (
    (_INVALID, ("invalid http/s url", "invalid url", "invalid port", "invalid address")),
    (_TIMEOUT, ("timeout", "timed out", "etimedout")),
    (_REFUSED, ("connection refused", "econnrefused", "actively refused")),
    (_UNREACHABLE, ("dns", "getaddrinfo", "enotfound", "eai_again", "name or service not known",
                    "network unreachable", "network is unreachable", "address unreachable", "no route to host")),
    (_AUTH, ("unauthorized", "forbidden", "authentication", "authorization")),
    (_ENDPOINT, ("endpoint not found", "404 not found", "wrong path")),
    (_PROTOCOL, ("protocol", "invalid sse", "unexpected content-type", "unexpected content type", "text/html")),
)


async def _check_initialize_response(response: httpx.Response) -> None:
    """Preserve failures the Streamable HTTP client otherwise masks during initialization."""
    if response.request.method != "POST":
        return
    content_type = response.headers.get("content-type", "").lower()
    wrong_type = response.status_code == 200 and not content_type.startswith(("application/json", "text/event-stream"))
    if response.status_code != 404 and not wrong_type:
        return
    # A 404 on an established session means session expiry. Leave those responses,
    # as well as notification acknowledgements, to the MCP client.
    try:
        payload = json.loads(response.request.content)
    except (httpx.RequestNotRead, ValueError):
        return
    if isinstance(payload, dict) and payload.get("method") == "initialize":
        response.raise_for_status()
        raise ValueError(_PROTOCOL)


def streamable_client_factory(factory):
    """Keep the selected TLS policy and inspect only MCP handshake responses."""
    return partial(factory, event_hooks={"response": [_check_initialize_response]})


def format_mcp_connection_error(exc: BaseException) -> str:
    """Prefer typed causes in FastMCP task groups over wrapper messages."""
    if str(exc) == OPENAPI_REGISTRATION_UNAVAILABLE:
        return OPENAPI_REGISTRATION_UNAVAILABLE
    candidates = list(iter_leaf_exceptions(exc))
    fallback = _FAILED
    for error in candidates:
        if isinstance(error, (TimeoutError, httpx.TimeoutException)):
            return _TIMEOUT
        if isinstance(error, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
            return _INVALID
        if isinstance(error, httpx.HTTPStatusError):
            return _HTTP_ERRORS.get(error.response.status_code, _FAILED)
        if isinstance(error, ConnectionRefusedError):
            return _REFUSED
        if isinstance(error, socket.gaierror):
            return _UNREACHABLE
        if isinstance(error, httpx.ConnectError):
            fallback = _UNREACHABLE

    for error in candidates:
        # A host, port or query parameter may itself contain "timeout" or a status code.
        text = re.sub(r"https?://\S+", "", str(error).lower())
        status = re.search(r"\b(401|403|404|405|406|408|415|504)\b", text)
        if status:
            return _HTTP_ERRORS[int(status.group())]
        for message, keywords in _MESSAGES:
            if any(keyword in text for keyword in keywords):
                return message
    return fallback
