# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Browser authentication responses with an isolated Management transport."""

import json
from http.cookies import SimpleCookie
from types import SimpleNamespace

import httpx
import pytest
from starlette.requests import Request

from gateway.utils.configuration import GatewaySettings, load_settings
from gateway.proxy.browser_auth import browser_error, forward_browser_auth
from gateway.security.browser_session import ACCESS, OAUTH_PENDING, REFRESH, SCOPE, SIGNED_OUT, BrowserSession


@pytest.fixture
def auth_request():
    async def receive():
        return {"type": "http.request", "body": b""}

    def request_for(operation, *, method="POST", host=b"web.test:3000", headers=(), settings=None):
        path = "/api/user/" + operation
        request = Request({
            "type": "http", "method": method, "path": path, "query_string": b"",
            "headers": [(b"host", host), *headers],
            "gateway.exposure": SimpleNamespace(path=path),
        }, receive=receive)
        request.scope["gateway.browser_session"] = BrowserSession.from_request(
            request, settings or GatewaySettings(web_scheme="https", web_base_path="/team/web"),
        )
        return request

    return request_for


async def forward(request, upstream, *, headers=()):
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        return await forward_browser_auth(request, "http://management.test" + request.url.path, headers, client)


@pytest.mark.parametrize("exception,status,detail", [
    (httpx.ReadTimeout, 504, "Upstream timeout"),
    (httpx.ConnectError, 502, "Upstream unavailable"),
])
async def test_upstream_transport_errors_return_no_store_and_expire_legacy_marker(auth_request, exception, status, detail):
    def upstream(request):
        raise exception("internal fixture message", request=request)

    request = auth_request("signin", headers=[(b"cookie", b"nexent_can_refresh=1")])
    response = await forward(request, upstream)

    assert response.status_code == status
    assert json.loads(response.body) == {"detail": detail}
    assert response.headers["cache-control"] == "no-store"
    marker = SimpleCookie(response.headers["set-cookie"])["nexent_can_refresh"]
    assert marker.value == "" and marker["max-age"] == "0" and marker["path"] == "/team/web"


@pytest.mark.parametrize("operation,upstream_response", [
    ("signin", httpx.Response(200, text="unexpected upstream body")),
    ("signin", httpx.Response(200, json=[])),
    ("signin", httpx.Response(200, json={"data": []})),
    ("signin", httpx.Response(200, json={"data": {"session": {"access_token": "placeholder"}}})),
    ("signin", httpx.Response(200, json={"data": {"session": {
        "access_token": "placeholder", "refresh_token": [], "expires_in_seconds": 60,
    }}})),
    ("signin", httpx.Response(400, json={"data": [{"refresh_token": "placeholder"}]})),
    ("oauth/callback", httpx.Response(400, json={"data": {"oauth_error": "cancelled", "oauth_error_description": 1}})),
    ("oauth/callback", httpx.Response(200, json={"data": {"requires_account_completion": True, "pending_token": []}})),
    ("cas/callback", httpx.Response(200, json={"data": {
        "session": {"access_token": "placeholder", "expires_in_seconds": 60}, "redirect_url": "relative",
    }})),
], ids=[
    "unexpected-content-type", "invalid-json-envelope", "invalid-session-envelope", "missing-expiry",
    "invalid-refresh-token", "credential-in-error", "invalid-oauth-error", "invalid-pending-token",
    "invalid-cas-target",
])
async def test_invalid_upstream_auth_responses_do_not_reach_browser(auth_request, operation, upstream_response):
    method = "POST" if operation == "signin" else "GET"
    response = await forward(auth_request(operation, method=method), lambda _: upstream_response)

    assert response.status_code == 502
    assert json.loads(response.body) == {"detail": "Invalid authentication response"}
    assert response.headers["cache-control"] == "no-store"
    assert "location" not in response.headers and "set-cookie" not in response.headers


@pytest.mark.parametrize("origin,extra_headers", [
    (b"https://web.test:invalid", []),
    (b"https://web.test:3000/path", []),
    (b"https://web.test:3000?query", []),
    (b"https://web.test:3000#fragment", []),
    (b"https://user@web.test:3000", []),
    (b"https://web.test:3000", [(b"origin", b"https://web.test:3000")]),
    (b"https://web.test:3000", [(b"host", b"web.test:3000")]),
    (b"https://web.test:3000", [(b"sec-fetch-site", b"same-origin"), (b"sec-fetch-site", b"cross-site")]),
])
async def test_invalid_public_origin_is_denied_before_refresh_is_forwarded(auth_request, origin, extra_headers):
    request = auth_request("refresh_token", headers=[
        (b"origin", origin), (b"cookie", b"nexent_refresh_token=placeholder"), *extra_headers,
    ])

    def upstream(_):
        pytest.fail("Malformed Origin must be rejected before contacting Management")

    response = await forward(request, upstream)

    assert response.status_code == 403
    assert response.body == b""
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("configured,host,origin,expected", [
    ("https://portal.test", b"portal.test:443", b"https://portal.test", 200),
    ("https://portal.test:443", b"portal.test", b"https://portal.test:443", 200),
    ("https://portal.test:8443", b"PORTAL.test:8443", b"https://portal.test:8443", 200),
    ("https://portal.test:8443", b"portal.test", b"https://portal.test:8443", 403),
    ("https://portal.test", b"portal.test:8443", b"https://portal.test:8443", 403),
    ("https://portal.test", b"other.test", b"https://other.test", 403),
    ("https://portal.test", b"other.test", b"https://portal.test", 403),
    ("https://portal.test", b"portal.test", b"http://portal.test", 403),
])
async def test_refresh_honors_configured_public_origin(auth_request, configured, host, origin, expected):
    # TLS terminates at the proxy while the Web container uses its default HTTP listener.
    settings = load_settings({"NEXENT_WEB_PUBLIC_ORIGIN": configured, "NEXENT_AUTH_COOKIE_SECURE": "false"})
    request = auth_request("refresh_token", settings=settings, host=host, headers=[
        (b"origin", origin), (b"cookie", b"nexent_refresh_token=fixture"),
        (b"x-forwarded-host", b"portal.test"), (b"x-forwarded-proto", b"https"),
    ])

    def upstream(forwarded):
        assert expected == 200
        assert json.loads(forwarded.content) == {"refresh_token": "fixture"}
        return httpx.Response(200, json={"data": {"session": {"access_token": "renewed", "expires_in_seconds": 60}}})

    response = await forward(request, upstream)
    assert response.status_code == expected
    if expected == 200:
        jar = SimpleCookie()
        for cookie in response.headers.getlist("set-cookie"):
            jar.load(cookie)
        assert jar[ACCESS].value == "renewed"
        assert jar[ACCESS]["secure"]
        assert jar[REFRESH].value == "" and jar[REFRESH]["max-age"] == "0"
        assert jar[REFRESH]["httponly"] and jar[REFRESH]["secure"]
    else:
        assert not response.body and "set-cookie" not in response.headers


async def test_refresh_preserves_an_empty_management_response(auth_request):
    request = auth_request("refresh_token", headers=[
        (b"origin", b"https://web.test:3000"), (b"cookie", b"nexent_refresh_token=fixture"),
    ])

    def upstream(request):
        assert json.loads(request.content) == {"refresh_token": "fixture"}
        return httpx.Response(204)

    response = await forward(request, upstream)

    assert response.status_code == 204
    assert response.body == b""
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers


async def test_pending_oauth_uses_default_locale_and_drops_caller_supplied_token(auth_request):
    pending = {"requires_account_completion": True, "pending_token": "pending-fixture"}
    response = await forward(auth_request("oauth/callback", method="GET"),
                             lambda _: httpx.Response(200, json={"data": pending}))

    assert response.status_code == 302
    assert response.headers["location"] == "/team/web/zh/oauth/complete"
    pending_cookie = SimpleCookie(response.headers["set-cookie"])[OAUTH_PENDING]
    assert pending_cookie.value == "pending-fixture" and pending_cookie["httponly"]

    def upstream(request):
        assert "x-oauth-pending-token" not in request.headers
        return httpx.Response(400, json={"detail": "Pending OAuth session is missing"})

    response = await forward(auth_request("oauth/pending", method="GET"), upstream,
                             headers=[("x-oauth-pending-token", "untrusted-fixture")])
    assert response.status_code == 400
    assert json.loads(response.body) == {"detail": "Pending OAuth session is missing"}
    assert response.headers["cache-control"] == "no-store"


async def test_cas_callback_without_target_redirects_to_the_deployment_root(auth_request):
    data = {"session": {"access_token": "fixture", "expires_in_seconds": 60}}
    response = await forward(auth_request("cas/callback", method="GET"),
                             lambda _: httpx.Response(200, json={"data": data}))

    assert response.status_code == 302
    assert response.headers["location"] == "/team/web/"
    assert response.headers["cache-control"] == "no-store"
    jar = SimpleCookie()
    for header in response.headers.getlist("set-cookie"):
        jar.load(header)
    scope = jar[SCOPE].value
    assert scope.startswith("cas-")
    assert jar[f"{ACCESS}_{scope}"]["max-age"] == "60"


@pytest.mark.parametrize("operation,status,message", [
    ("revoke", 401, "Invalid or missing credentials"),
    ("logout", 503, "Identity service unavailable"),
    ("signin", 503, "Identity service unavailable"),
])
def test_browser_identity_error_clears_credentials_only_for_logout_or_revoke(auth_request, operation, status, message):
    response = browser_error(auth_request(operation), status, message)

    assert response.status_code == status
    assert json.loads(response.body) == {"message": message}
    assert response.headers["cache-control"] == "no-store"
    jar = SimpleCookie()
    for header in response.headers.getlist("set-cookie"):
        jar.load(header)
    if operation == "signin":
        assert not jar
    else:
        assert jar[ACCESS]["max-age"] == "0" and jar[REFRESH]["max-age"] == "0"
        assert jar[OAUTH_PENDING]["max-age"] == "0" and jar[SIGNED_OUT].value == "1"
