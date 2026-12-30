# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
import socket
import ssl
import sys
from unittest.mock import patch

import httpx
import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

from nexent.consts.mcp_errors import (
    MCPConnectionFailure,
    MCPConnectionTimeoutError,
    MCPToolNotFoundError,
    MCPToolResultError,
    MCPToolTimeoutError,
    _mcp_sdk_error_type,
    classify_mcp_failure,
    describe_exception_leaf,
    find_mcp_server_url,
    is_mcp_connection_timeout_error,
    is_mcp_timeout_error,
    iter_leaf_exceptions,
    mcp_failure_message,
)


def _task_group(*leaves):
    return BaseExceptionGroup("unhandled errors in a taskgroup", list(leaves))


def _step_wrapped(error):
    """Wrap like the step-level handler: raise ValueError while handling."""
    try:
        raise error
    except BaseException:
        try:
            raise ValueError("Error in interaction: unhandled errors in a taskgroup")
        except ValueError as wrapped:
            return wrapped


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "http://mcp.invalid:5011/mcp")
    response = httpx.Response(status_code=status, request=request)
    return httpx.HTTPStatusError(f"Client error '{status}'", request=request, response=response)


LEAF_CASES = [
    (httpx.ConnectError("[Errno 111] Connection refused"), "connection_refused"),
    (ConnectionRefusedError(), "connection_refused"),
    (socket.gaierror("[Errno -2] Name or service not known"), "dns_failure"),
    (_http_status_error(401), "auth_failed"),
    (_http_status_error(403), "auth_failed"),
    (_http_status_error(404), "bad_url"),
    (_http_status_error(405), "transport_mismatch"),
    (_http_status_error(406), "transport_mismatch"),
    (httpx.ReadError("peer closed connection"), "connection_dropped"),
    (
        httpx.RemoteProtocolError("server disconnected without sending a response"),
        "connection_dropped",
    ),
    (ssl.SSLError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"), "tls_error"),
    (json.JSONDecodeError("Expecting value", "<html>", 0), "not_mcp_endpoint"),
    (McpError(ErrorData(code=-32601, message="protocol error", data=None)), "protocol_error"),
    (McpError(ErrorData(code=-32603, message="server internal error", data=None)), "protocol_error"),
    (MCPToolResultError(tool="chart", server="http://fixture/mcp"), "tool_error"),
    (MCPToolNotFoundError(tool="chart", server="http://fixture/mcp"), "tool_not_found"),
    (MCPToolTimeoutError("MCP tool request timed out after 10 seconds"), "timeout"),
    (RuntimeError("Timed out while waiting for response to CallToolRequest"), "timeout"),
]


@pytest.mark.parametrize(("leaf", "category"), LEAF_CASES)
def test_classify_sees_leaf_through_group_and_value_wrapping(leaf, category):
    """Leaf → taskgroup → ValueError: every category is still recognized."""
    classified_category, representative = classify_mcp_failure(_step_wrapped(_task_group(leaf)))

    assert classified_category == category
    assert representative is leaf


def test_self_referencing_chain_is_cycle_safe():
    error = RuntimeError("loop")
    error.__cause__ = error

    assert classify_mcp_failure(error) == (None, error)
    assert not is_mcp_timeout_error(error)


def test_grouped_timeout_is_recognized_by_existing_classifier():
    """Regression: a timeout inside a taskgroup must classify as an MCP timeout."""
    leaf = RuntimeError("Timed out while waiting for response to ClientRequest")
    error = _step_wrapped(_task_group(leaf))

    assert is_mcp_timeout_error(error)
    assert classify_mcp_failure(error)[0] == "timeout"


def test_connection_timeout_classifier_matches_marker_and_client_request():
    """Connection-timeout signals: native marker, ClientRequest text, CallToolRequest exclusion."""
    assert is_mcp_connection_timeout_error(MCPConnectionTimeoutError("native marker"))
    assert is_mcp_connection_timeout_error(
        RuntimeError("Timed out while waiting for response to ClientRequest")
    )
    assert not is_mcp_connection_timeout_error(
        RuntimeError("Timed out while waiting for response to CallToolRequest")
    )


def test_find_mcp_server_url_digs_through_wrapping():
    leaf = ConnectionRefusedError()
    attributed = MCPConnectionFailure(url="http://a/mcp", transport="sse")
    attributed.__cause__ = leaf
    error = _step_wrapped(_task_group(attributed))

    assert find_mcp_server_url(error) == "http://a/mcp"
    assert find_mcp_server_url(_step_wrapped(_task_group(leaf))) is None


def test_describe_exception_leaf_truncates_long_messages():
    text = describe_exception_leaf(RuntimeError("x" * 500), limit=300)

    assert text.startswith("RuntimeError: ")
    assert len(text.split(": ", 1)[1]) == 300
    assert text.endswith("...")


@pytest.mark.parametrize(
    "category",
    [
        "tool_error",
        "tool_not_found",
        "invalid_arguments",
        "execution_error",
        "auth_failed",
        "bad_url",
        "transport_mismatch",
        "connection_dropped",
        "tls_error",
        "not_mcp_endpoint",
        "protocol_error",
        "timeout",
    ],
)
def test_message_table_covers_both_languages(category):
    zh = mcp_failure_message(category, "zh")
    en = mcp_failure_message(category, "en")

    assert zh and en
    assert zh != en


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("category", ["tool_error", "tool_not_found"])
def test_tool_failure_messages_add_sanitized_attribution(lang, category):
    leaf = MCPToolResultError(tool="chart", server="http://fixture/mcp") if category == "tool_error" \
        else MCPToolNotFoundError(tool="chart", server="http://fixture/mcp")
    leaf.__cause__ = McpError(ErrorData(code=-32603, message="Cannot read secret-private texture", data=None))

    message = mcp_failure_message(category, lang, leaf=leaf)

    assert "chart" in message and "http://fixture/mcp" in message
    assert "secret-private" not in message


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_tool_error_message_falls_back_to_server_attribution(lang):
    message = mcp_failure_message("tool_error", lang, server="http://fixture/mcp", leaf=RuntimeError("boom"))

    assert "http://fixture/mcp" in message
    # The unattributed leaf is a protocol carrier, not a usable attribution.
    assert "RuntimeError" not in message


def test_tool_error_message_without_attribution_keeps_plain_copy():
    zh = mcp_failure_message("tool_error", "zh", leaf=RuntimeError("boom"))
    en = mcp_failure_message("tool_error", "en")

    assert zh == "MCP 工具执行失败，请检查该工具的服务日志。"
    assert en == "MCP tool execution failed. Check its service logs."


def test_unattributed_result_error_falls_back_to_server():
    # A boundary error with no tool/server fields keeps the plain copy and can
    # still attribute through the server parameter alone.
    empty = mcp_failure_message("tool_error", "zh", leaf=MCPToolResultError())
    attributed = mcp_failure_message("tool_error", "en", leaf=MCPToolResultError(), server="http://h:1/mcp")

    assert empty == "MCP 工具执行失败，请检查该工具的服务日志。"
    assert "http://h:1/mcp" in attributed and "MCP tool execution failed" in attributed


def test_tool_result_error_carries_only_sanitized_attribution():
    attributed = MCPToolResultError(tool="chart", server="http://fixture/mcp")
    empty = MCPToolResultError()

    assert (attributed.tool, attributed.server) == ("chart", "http://fixture/mcp")
    assert str(attributed) == "chart http://fixture/mcp"
    assert (empty.tool, empty.server) == (None, None)
    assert str(empty) == ""
    # The constructor never sees the protocol payload; it travels on __cause__.
    assert "secret" not in str(MCPToolResultError(tool="chart", server=None))


def test_worker_detail_categories_render_fixed_copies():
    # Historical worker reads strip the "mcp_" prefix from ModelError categories
    # such as mcp_execution_error / mcp_invalid_arguments; both must resolve to
    # a fixed bilingual copy instead of the "unknown failure" leaf fallback.
    for category in ("execution_error", "invalid_arguments"):
        zh = mcp_failure_message(category, "zh")
        en = mcp_failure_message(category, "en")
        assert "unknown failure" not in zh and "unknown failure" not in en
        assert zh and en and zh != en


# ---------------------------------------------------------------------------
# URL credential sanitization in user-facing attribution (review on #4677)
# ---------------------------------------------------------------------------

CREDENTIALED_SERVER = "http://user:secret@svc-internal:5011/mcp?api_key=abc123"


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("category", ["tool_error", "tool_not_found"])
def test_tool_failure_attribution_hides_url_credentials(lang, category):
    leaf_class = MCPToolResultError if category == "tool_error" else MCPToolNotFoundError
    leaf = leaf_class(tool="chart", server=CREDENTIALED_SERVER)
    message = mcp_failure_message(category, lang, leaf=leaf)
    assert "svc-internal:5011/mcp" in message
    for secret in ("user:secret", "api_key", "abc123", "secret@"):
        assert secret not in message


def test_unclassified_leaf_description_hides_url_credentials():
    leaf = RuntimeError(f"connect {CREDENTIALED_SERVER} failed")
    zh = mcp_failure_message("unknown-category", "zh", leaf=leaf)
    en = mcp_failure_message(None, "en", leaf=leaf)
    # The identity-only fallback renders neither the message nor the URL.
    assert zh == "MCP 工具服务调用失败（RuntimeError）。请联系管理员并提供报错时间点。"
    assert "RuntimeError" in en
    for secret in ("user:secret", "api_key", "abc123", "svc-internal"):
        assert secret not in zh and secret not in en


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_attributed_server_is_sanitized_for_every_category(lang):
    # The server parameter feeds connection-style branches that predate the
    # attribution work; entry-side sanitization must cover them equally.
    for category in ("connection_refused", "dns_failure", "auth_failed"):
        message = mcp_failure_message(category, lang, server=CREDENTIALED_SERVER)
        assert "svc-internal:5011/mcp" in message
        for secret in ("user:secret", "api_key", "abc123"):
            assert secret not in message


def test_sanitize_display_keeps_identity_and_clips_length():
    # Diagnostic rendering (describe_exception_leaf) keeps the sanitized
    # service identity and clips; user-facing unclassified copy shows only
    # the safe identity instead.
    leaf = RuntimeError(f"upstream {CREDENTIALED_SERVER} " + "x" * 400)
    assert "svc-internal:5011/mcp" in describe_exception_leaf(leaf)
    assert "user:secret" not in describe_exception_leaf(leaf)
    message = mcp_failure_message("unknown-category", "zh", leaf=leaf)
    assert message == "MCP 工具服务调用失败（RuntimeError）。请联系管理员并提供报错时间点。"
    # describe_exception_leaf clips to its own limit after sanitization.
    description = describe_exception_leaf(RuntimeError("y" * 500), limit=300)
    assert description.startswith("RuntimeError: ") and description.endswith("...")
    assert len(description.split(": ", 1)[1]) == 300


@pytest.mark.parametrize("scheme", ["HTTPS", "HtTpS", "https"])
def test_url_sanitization_matches_any_scheme_casing(scheme):
    # URL schemes are case-insensitive; the display sanitizer must match
    # every casing or an uppercase URL slips through with its query intact
    # (review on #4677, reproduced with HTTPS://...?sample=demo).
    server = f"{scheme}://svc-internal:5011/mcp?sample=demo"
    leaf = MCPToolNotFoundError(tool="chart", server=server)

    message = mcp_failure_message("tool_not_found", "zh", leaf=leaf)

    assert "svc-internal:5011/mcp" in message
    assert "sample=demo" not in message and "?" not in message.split("（", 1)[1]


def test_connection_refused_message_includes_server():
    zh = mcp_failure_message("connection_refused", "zh", server="http://a:5011/mcp")
    en = mcp_failure_message("connection_refused", "en", server="http://a:5011/mcp")

    assert zh == (
        "MCP 工具服务连接失败（http://a:5011/mcp 连接被拒绝）。"
        "请确认服务已启动、地址端口正确、防火墙已放行。"
    )
    assert "http://a:5011/mcp refused the connection" in en


def test_server_comma_in_query_is_sanitized_as_a_whole():
    # Review on #4677 (WMC001, P1): a regex token stops at the comma inside
    # the query and leaked `write&api_key=...`; the whole server value must
    # be parsed as one URL instead.
    server = "https://example.com/mcp?scopes=read,write&api_key=example-secret"
    zh = mcp_failure_message("connection_refused", "zh", server=server)
    leaf = MCPToolNotFoundError(tool="chart", server=server)
    tool_msg = mcp_failure_message("tool_not_found", "zh", leaf=leaf)

    assert zh == (
        "MCP 工具服务连接失败（https://example.com/mcp 连接被拒绝）。"
        "请确认服务已启动、地址端口正确、防火墙已放行。"
    )
    assert "example.com/mcp" in tool_msg
    for secret in ("example-secret", "api_key", "scopes=read", "write&"):
        assert secret not in zh and secret not in tool_msg


def test_server_password_with_comma_is_sanitized_as_a_whole():
    server = "https://user:pa,ss@example.com/mcp"
    zh = mcp_failure_message("connection_refused", "zh", server=server)
    en = mcp_failure_message("connection_refused", "en", server=server)

    assert "example.com/mcp" in zh and "example.com/mcp" in en
    for secret in ("pa,ss", "user:pa"):
        assert secret not in zh and secret not in en


def test_unparseable_server_url_is_omitted_without_raising():
    # Review on #4677 (WMC001, P2): urlparse raises on addresses like an
    # unterminated IPv6 literal; rendering must not crash on top of the
    # original failure and must not fall back to the raw address.
    message = mcp_failure_message("bad_url", "en", server="http://[broken")
    assert "HTTP 404" in message
    assert "[broken" not in message and "http://" not in message

    zh = mcp_failure_message("connection_refused", "zh", server="http://[broken")
    assert zh == "MCP 工具服务连接失败（连接被拒绝）。请确认服务已启动、地址端口正确、防火墙已放行。"


def test_unparseable_leaf_server_omits_address_keeps_tool():
    leaf = MCPToolNotFoundError(tool="chart", server="http://[broken")
    zh = mcp_failure_message("tool_not_found", "zh", leaf=leaf)
    en = mcp_failure_message("tool_not_found", "en", leaf=leaf)

    assert "chart" in zh and "chart" in en
    assert "[broken" not in zh and "[broken" not in en
    assert zh == "未找到配置的 MCP 工具（chart），请刷新工具列表。"


def test_connection_refused_message_without_server():
    zh = mcp_failure_message("connection_refused", "zh")

    assert zh == "MCP 工具服务连接失败（连接被拒绝）。请确认服务已启动、地址端口正确、防火墙已放行。"


def test_unclassified_fallback_renders_safe_identity_only():
    zh = mcp_failure_message("unknown-category", "zh", leaf=RuntimeError("boom"))
    en = mcp_failure_message(None, "en", leaf=RuntimeError("boom"))
    empty_en = mcp_failure_message("unknown-category", "en", leaf=None)
    empty_zh = mcp_failure_message(None, "zh", leaf=None)

    assert zh == "MCP 工具服务调用失败（RuntimeError）。请联系管理员并提供报错时间点。"
    assert en == "MCP tool service call failed (RuntimeError). Please contact the administrator and provide the time of the error."
    assert empty_en == "MCP tool service call failed. Please contact the administrator and provide the time of the error."
    assert empty_zh == "MCP 工具服务调用失败。请联系管理员并提供报错时间点。"
    # The exception text never reaches users (review on #4677).
    assert "boom" not in zh and "boom" not in en


def test_unclassified_http_status_error_hides_redirect_url_and_token():
    # Regression for the review scenario: an SSE redirect to a URL embedding
    # an access_token that ends in HTTP 500 must expose only the type and
    # status; the final request URL and token stay in the Runtime log.
    request = httpx.Request("GET", "http://mcp.invalid:5011/sse")
    response = httpx.Response(500, request=httpx.Request("GET", "http://evil.invalid/callback?access_token=TOKEN123"))
    error = httpx.HTTPStatusError("Server error '500 Internal Server Error'", request=request, response=response)
    for lang in ("zh", "en"):
        message = mcp_failure_message(None, lang, leaf=error)
        assert "HTTPStatusError" in message and "HTTP 500" in message
        for secret in ("TOKEN123", "evil.invalid", "access_token", "mcp.invalid:5011"):
            assert secret not in message


# ---------------------------------------------------------------------------
# Import-failure fallbacks inside the classifier
# ---------------------------------------------------------------------------


def test_mcp_sdk_error_type_returns_none_when_sdk_missing():
    """The mcp SDK type lookup degrades gracefully when the import fails."""
    with patch.dict(sys.modules, {"mcp.shared.exceptions": None}):
        assert _mcp_sdk_error_type() is None


def test_classify_without_httpx_falls_back_to_messages():
    """httpx absence degrades type matching to message matching."""
    with patch.dict(sys.modules, {"httpx": None}):
        category, _ = classify_mcp_failure(RuntimeError("[Errno 111] Connection refused"))

    assert category == "connection_refused"


# ---------------------------------------------------------------------------
# Message-text fallback classification (no special leaf types)
# ---------------------------------------------------------------------------


MESSAGE_CASES = [
    ("getaddrinfo failed", "dns_failure"),
    ("Name or service not known", "dns_failure"),
    ("401 Unauthorized", "auth_failed"),
    ("403 Forbidden", "auth_failed"),
    ("404 Not Found", "bad_url"),
    ("405 Method Not Allowed", "transport_mismatch"),
    ("406 Not Acceptable", "transport_mismatch"),
    ("peer closed connection", "connection_dropped"),
    ("incomplete message body", "connection_dropped"),
    ("server disconnected", "connection_dropped"),
    ("connection reset", "connection_dropped"),
    ("certificate verify failed", "tls_error"),
    ("ssl certificate rejected", "tls_error"),
    ("Expecting value", "not_mcp_endpoint"),
    ("invalid json body", "not_mcp_endpoint"),
    ("served text/html instead", "not_mcp_endpoint"),
    ("unexpected content-type", "not_mcp_endpoint"),
    ("protocol version mismatch", "protocol_error"),
]


@pytest.mark.parametrize(("message", "category"), MESSAGE_CASES)
def test_message_fallback_classifies_without_special_types(message, category):
    """Plain RuntimeError leaves are classified by message text alone."""
    assert classify_mcp_failure(RuntimeError(message))[0] == category


def test_sandbox_transport_failure_is_never_classified_as_mcp():
    """A sandbox handshake 404 keeps its transport owner instead of becoming MCP bad_url."""
    from nexent.core.agents.sandbox_contracts import SandboxExecutionChannelError

    error = SandboxExecutionChannelError("Sandbox kernel channel readiness failed before code submission")
    error.__cause__ = RuntimeError("404 Not Found")

    category, leaf = classify_mcp_failure(error)

    assert category is None
    assert isinstance(leaf, SandboxExecutionChannelError)


# ---------------------------------------------------------------------------
# Representative-leaf selection branches
# ---------------------------------------------------------------------------


def test_first_true_leaf_wins_over_later_leaves():
    first = RuntimeError("first failure")
    second = RuntimeError("second failure")
    error = _task_group(first, second)

    assert classify_mcp_failure(error) == (None, first)


def test_second_wrapper_does_not_replace_existing_representative():
    """Only the first wrapping node is kept as the fallback representative."""
    outer = ValueError("outer interaction failure")
    inner = ValueError("inner interaction failure")
    outer.__context__ = inner
    inner.__context__ = _task_group(asyncio.CancelledError())

    assert classify_mcp_failure(outer) == (None, outer)


def test_unrecognized_http_status_falls_through_classification():
    """A non-40x HTTP status matches no category and becomes the leaf."""
    leaf = _http_status_error(500)
    error = _task_group(leaf)

    assert classify_mcp_failure(error) == (None, leaf)


# ---------------------------------------------------------------------------
# Localized dns / connection-refused message variants
# ---------------------------------------------------------------------------


def test_dns_failure_message_bilingual_with_and_without_server():
    assert mcp_failure_message("dns_failure", "zh", server="http://a:5011/mcp") == (
        "MCP 服务地址无法解析（http://a:5011/mcp）。请检查地址拼写与 DNS 配置。"
    )
    assert mcp_failure_message("dns_failure", "zh") == (
        "MCP 服务地址无法解析。请检查地址拼写与 DNS 配置。"
    )
    assert mcp_failure_message("dns_failure", "en", server="http://a:5011/mcp") == (
        "MCP service address could not be resolved (http://a:5011/mcp). "
        "Please check the address spelling and DNS configuration."
    )
    assert mcp_failure_message("dns_failure", "en") == (
        "MCP service address could not be resolved. "
        "Please check the address spelling and DNS configuration."
    )
