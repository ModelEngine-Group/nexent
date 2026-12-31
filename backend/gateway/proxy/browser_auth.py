# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Translate the Web login contract over the existing Management identity API."""

import json
from urllib.parse import urlencode

import httpx
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from gateway.utils.origin import DEFAULT_PORT, HttpOrigin
from gateway.proxy.routing import filtered_headers
from gateway.security.browser_session import OAUTH_PENDING, REFRESH, valid_cookie_token

AUTH_PATHS = frozenset("/api/user/" + name for name in (
    "signin", "signup", "password", "refresh_token", "logout", "revoke", "oauth/callback", "oauth/link",
    "oauth/pending", "oauth/complete", "cas/config", "cas/login", "cas/callback",
    "cas/renew", "cas/renew_callback", "cas/logout_callback",
))
_SESSION_PATHS = {"signin", "signup", "password", "refresh_token", "oauth/complete", "oauth/callback",
                  "cas/callback", "cas/renew_callback"}
_SECRET_FIELDS = {"access_token", "refresh_token", "pending_token"}
_CAS_SUCCESS = ('<!doctype html><html><body><script>window.parent && window.parent.postMessage('
                '{ type: "cas-renew-success" }, window.location.origin);</script></body></html>')


class InvalidAuthResponse(ValueError):
    pass


def _contains_credential(data):
    if isinstance(data, list):
        return any(_contains_credential(item) for item in data)
    if isinstance(data, dict):
        return bool(_SECRET_FIELDS.intersection(data)) or any(_contains_credential(value) for value in data.values())
    return False


def _validate_session(session):
    if not isinstance(session, dict) or not valid_cookie_token(session.get("access_token")):
        raise InvalidAuthResponse
    if "refresh_token" in session and session["refresh_token"] != "" and not valid_cookie_token(session["refresh_token"]):
        raise InvalidAuthResponse
    times = {"expires_at", "expires_in_seconds", "refresh_expires_at"}
    for key in times.intersection(session):
        if type(session[key]) is not int or session[key] < 0:
            raise InvalidAuthResponse
    if not {"expires_at", "expires_in_seconds"}.intersection(session):
        raise InvalidAuthResponse


def _same_origin(request, settings):
    origins = request.headers.getlist("origin")
    hosts = request.headers.getlist("host")
    sites = request.headers.getlist("sec-fetch-site")
    if len(origins) != 1 or len(hosts) != 1 or (sites and sites != ["same-origin"]):
        return False
    try:
        origin = HttpOrigin.parse(origins[0])
        configured = settings.web_public_origin
        scheme = configured.scheme if configured else settings.web_scheme
        # Web preserves the public Host, including its port when nonstandard.
        if origin != HttpOrigin.parse(f"{scheme}://{hosts[0]}"):
            return False
        if configured:
            return origin == configured
        return origin.port in (DEFAULT_PORT[scheme], 3000, 30000)
    except ValueError:
        return False


def _finish(response, browser, upstream=None):
    # Preserve multiple Set-Cookie headers while dropping stale body validators and encodings.
    if upstream is not None:
        for key, value in filtered_headers(upstream.headers.multi_items()):
            if key.lower() not in {"content-type", "content-length", "content-encoding", "cache-control", "etag",
                                   "last-modified", "content-md5", "location"}:
                response.headers.append(key, value)
    if "nexent_can_refresh" in browser.cookies:
        browser.cookie(response, "nexent_can_refresh", "", 0)
    response.headers["cache-control"] = "no-store"
    return response


def _session_response(operation, payload, data, browser, status):
    session = data.get("session")
    _validate_session(session)
    public = {**payload, "data": {**data, "session": {
        key: session[key] for key in ("expires_at", "expires_in_seconds") if key in session
    }}}
    if _contains_credential(public):
        raise InvalidAuthResponse
    base = browser.settings.web_base_path
    if operation == "cas/renew_callback":
        if not browser.can_renew_cas(session):
            return Response(status_code=409)
        response = HTMLResponse(_CAS_SUCCESS)
    elif operation == "cas/callback":
        target = data.get("redirect_url") or "/"
        if not isinstance(target, str) or not target.startswith("/") or target.startswith("//") or "\\" in target:
            raise InvalidAuthResponse
        response = RedirectResponse(base + "/" if target == "/" else target, 302)
    elif operation == "oauth/callback":
        response = RedirectResponse(base + "/", 302)
    else:
        response = JSONResponse(public, status_code=status)
    browser.save(response, session, renew=operation in {"password", "refresh_token", "cas/renew_callback"},
                 cas=operation == "cas/callback")
    if operation == "oauth/complete":
        browser.cookie(response, OAUTH_PENDING, "", 0)
    return response


def _translate(request, upstream, browser):
    operation = request.scope["gateway.exposure"].path.removeprefix("/api/user/")
    status = upstream.status_code
    if status in {301, 302, 303, 307, 308} and upstream.headers.get("location"):
        return RedirectResponse(upstream.headers["location"], status)
    if status == 204:
        return Response(status_code=status)
    kind = upstream.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if kind == "text/html" and operation in {"cas/renew", "cas/renew_callback"}:
        return HTMLResponse(upstream.content, status_code=status)
    if kind != "application/json":
        raise InvalidAuthResponse
    payload = upstream.json()
    if not isinstance(payload, dict):
        raise InvalidAuthResponse
    data = payload.get("data")
    if operation == "oauth/callback" and isinstance(data, dict):
        root = browser.settings.web_base_path
        if data.get("oauth_error"):
            fields = {"oauth_error": data["oauth_error"], "oauth_error_description": data.get("oauth_error_description", "")}
            if not all(isinstance(value, str) for value in fields.values()):
                raise InvalidAuthResponse
            return RedirectResponse(root + "/?" + urlencode(fields), 302)
        if status < 300 and data.get("requires_account_completion"):
            pending = data.get("pending_token")
            if not valid_cookie_token(pending):
                raise InvalidAuthResponse
            locale = "en" if browser.cookies.get("NEXT_LOCALE") == "en" else "zh"
            response = RedirectResponse(f"{root}/{locale}/oauth/complete", 302)
            browser.cookie(response, OAUTH_PENDING, pending, 600)
            return response
    expects_session = operation in _SESSION_PATHS and not (operation == "cas/callback" and request.method == "POST")
    if status < 300 and expects_session:
        if not isinstance(data, dict):
            raise InvalidAuthResponse
        if not (operation == "signup" and "session" in data and data["session"] is None):
            return _session_response(operation, payload, data, browser, status)
    if _contains_credential(payload):
        raise InvalidAuthResponse
    response = JSONResponse(payload, status_code=status)
    if operation in {"logout", "revoke"}:
        browser.logout(response)
    return response


def browser_error(request, status, message):
    browser = request.scope["gateway.browser_session"]
    response = JSONResponse({"message": message}, status_code=status)
    if request.scope["gateway.exposure"].path in {"/api/user/logout", "/api/user/revoke"}:
        browser.logout(response)
    return _finish(response, browser)


async def forward_browser_auth(request, url, headers, client):
    browser = request.scope["gateway.browser_session"]
    path = request.scope["gateway.exposure"].path
    content = request.stream()
    if path == "/api/user/refresh_token":
        if not _same_origin(request, browser.settings):
            return _finish(Response(status_code=403), browser)
        refresh = browser.read(REFRESH)
        if not refresh or browser.scope.startswith("cas-"):
            return _finish(Response(status_code=204), browser)
        content = json.dumps({"refresh_token": refresh}).encode()
        headers = [(key, value) for key, value in headers if key.lower() not in
                   {"content-type", "content-length", "content-encoding"}]
        headers.append(("content-type", "application/json"))
    if path in {"/api/user/oauth/pending", "/api/user/oauth/complete"}:
        headers = [(key, value) for key, value in headers if key.lower() != "x-oauth-pending-token"]
        pending = browser.cookies.get(OAUTH_PENDING)
        if valid_cookie_token(pending):
            headers.append(("x-oauth-pending-token", pending))
    try:
        upstream = await client.request(request.method, url, headers=headers, content=content)
    except httpx.TimeoutException:
        return _finish(JSONResponse({"detail": "Upstream timeout"}, status_code=504), browser)
    except httpx.RequestError:
        return _finish(JSONResponse({"detail": "Upstream unavailable"}, status_code=502), browser)
    try:
        response = _translate(request, upstream, browser)
    except (InvalidAuthResponse, UnicodeDecodeError, json.JSONDecodeError):
        return _finish(JSONResponse({"detail": "Invalid authentication response"}, status_code=502), browser)
    return _finish(response, browser, upstream)
