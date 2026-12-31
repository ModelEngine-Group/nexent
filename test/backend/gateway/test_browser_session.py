# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Browser and native identity contracts through the real Gateway middleware."""

from contextlib import asynccontextmanager
from http.cookies import SimpleCookie
import json
import time

import httpx
import jwt
import pytest
from starlette.testclient import TestClient

from gateway.application import create_gateway_app
from gateway.utils.configuration import GatewaySettings, load_settings
from permission.identity.protocol import IDENTITY_HEADER, verify_identity
from gateway.security.browser_session import ACCESS, EXPIRY, OAUTH_PENDING, REFRESH, SCOPE, SIGNED_OUT, BrowserSession

KEY = "browser-gateway-contract-test-key-32-characters"
ORIGIN = "https://web.test:3000"
WEB = "/_web/api/user/"
NATIVE = "/api/user/"
GEN = "a" * 32


def token(subject="first"):
    now = int(time.time())
    return jwt.encode({"sub": subject, "ver": 1, "iss": "nexent", "aud": "authenticated",
                       "iat": now - 1, "exp": now + 1200}, KEY, algorithm="HS256")


def session(subject="first", **changes):
    return {"access_token": token(subject), "refresh_token": "rotating-local-secret",
            "expires_at": int(time.time()) + 70, "expires_in_seconds": 120,
            "refresh_expires_at": int(time.time()) + 800, **changes}


def cookies(response):
    jar = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        jar.load(header)
    return jar


async def principal(query):
    return {"kind": query["kind"], "user_id": query.get("user_id", "northbound"),
            "tenant_id": "tenant", "role": "USER"}


@asynccontextmanager
async def edge(upstream, *, base_url=ORIGIN, **settings):
    settings.setdefault("web_scheme", httpx.URL(base_url).scheme)
    settings = GatewaySettings(jwt_secret=KEY, signing_secret=KEY, **settings)
    app = create_gateway_app(settings=settings, transport=httpx.MockTransport(upstream), identity_lookup=principal)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base_url) as client:
            yield client


@pytest.mark.parametrize("prefix", ["", "/nexent"])
async def test_login_creates_scoped_cookies_and_native_json_is_unchanged(prefix):
    original = session()
    payload = {"message": "signed in", "data": {"user": {"id": "first"}, "session": original}}

    def upstream(req):
        assert req.url.raw_path == b"/api/user/signin?flag=a%2Fb"
        assert verify_identity(req.headers[IDENTITY_HEADER], "management", "POST", req.url.path,
                               req.url.query, key=KEY) is None
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()),
                              headers=[("content-type", "application/json"), ("transfer-encoding", "chunked"),
                                       ("set-cookie", "aux=one"),
                                       ("set-cookie", "aux2=two")])

    async with edge(upstream, web_base_path=prefix) as client:
        result = await client.post(WEB + "signin?flag=a%2Fb", json={})
        alias = await client.post(WEB + "signin/?flag=a%2Fb", json={})
        direct = await client.post(NATIVE + "signin?flag=a%2Fb", json={})
    assert alias.status_code == 200 and original["access_token"] not in alias.text
    assert direct.json() == payload
    assert direct.headers.get_list("set-cookie") == ["aux=one", "aux2=two"]
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json() == {"message": "signed in", "data": {"user": {"id": "first"},
                             "session": {key: original[key] for key in ("expires_at", "expires_in_seconds")}}}
    assert original["access_token"] not in result.text and original["refresh_token"] not in result.text
    assert int(result.headers["content-length"]) == len(result.content)
    assert "transfer-encoding" not in result.headers
    jar = cookies(result)
    scope = jar[SCOPE].value
    assert len(scope) == 32 and not scope.startswith("cas-")
    for name in (ACCESS, REFRESH, EXPIRY):
        item = jar[f"{name}_{scope}"]
        assert bool(item["httponly"]) == (name != EXPIRY)
        assert item["secure"] and item["samesite"] == "lax" and item["path"] == (prefix or "/")
    assert 68 <= int(jar[f"{ACCESS}_{scope}"]["max-age"]) <= 70
    assert 798 <= int(jar[f"{REFRESH}_{scope}"]["max-age"]) <= 800
    assert jar[f"{EXPIRY}_{scope}"].value == str(original["expires_at"])
    assert "aux" in jar and "aux2" in jar


@pytest.mark.parametrize("prefix", ["", "/nexent"])
async def test_password_change_replaces_browser_cookies_in_the_current_scope(prefix):
    current = token()
    replacement = session(access_token="replacement-access", refresh_token="replacement-refresh")
    body = {"old_password": "old-password", "new_password": "new-password"}
    payload = {"message": "Password updated", "data": {"session": replacement}}

    def upstream(req):
        assert req.url.path == "/api/user/password"
        assert req.method == "PUT" and json.loads(req.content) == body
        principal = verify_identity(req.headers[IDENTITY_HEADER], "management", "PUT", req.url.path,
                                    req.url.query, key=KEY)
        assert principal["user_id"] == "first"
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()),
                              headers={"content-type": "application/json"})

    async with edge(upstream, web_base_path=prefix) as client:
        browser = await client.put(WEB + "password", json=body, headers={
            "cookie": f"{SCOPE}={GEN}; {ACCESS}_{GEN}={current}",
        })
        native = await client.put(NATIVE + "password", json=body, headers={
            "authorization": "Bearer " + current,
        })
    assert browser.status_code == 200 and browser.headers["cache-control"] == "no-store"
    assert browser.json() == {"message": payload["message"], "data": {"session": {
        "expires_at": replacement["expires_at"], "expires_in_seconds": replacement["expires_in_seconds"],
    }}}
    jar = cookies(browser)
    assert set(jar) == {f"{name}_{GEN}" for name in (ACCESS, REFRESH, EXPIRY)}
    for name, field in ((ACCESS, "access_token"), (REFRESH, "refresh_token")):
        cookie = jar[f"{name}_{GEN}"]
        assert cookie.value == replacement[field]
        assert cookie["path"] == (prefix or "/") and cookie["httponly"] and cookie["secure"]
    assert native.json() == payload and not native.headers.get_list("set-cookie")


@pytest.mark.parametrize(("status", "payload", "expected"), [
    (403, {"detail": "Invalid old password"}, 403),
    (200, {"data": {"session": {"refresh_token": "unexpected-secret"}}}, 502),
])
async def test_password_change_failures_do_not_replace_browser_cookies(status, payload, expected):
    def upstream(req):
        return httpx.Response(status, stream=httpx.ByteStream(json.dumps(payload).encode()),
                              headers={"content-type": "application/json"})

    async with edge(upstream) as client:
        response = await client.put(WEB + "password", json={}, headers={
            "cookie": f"{SCOPE}={GEN}; {ACCESS}_{GEN}={token()}",
        })
    assert response.status_code == expected
    assert response.headers["cache-control"] == "no-store"
    assert "unexpected-secret" not in response.text
    assert not response.headers.get_list("set-cookie")


@pytest.mark.parametrize("cookie_value,explicit,expected", [
    (None, None, None), ("legacy", None, "legacy"), ("scoped", None, "scoped"),
    ("signed_out", None, None), ("missing_current", None, None), ("scoped", "header", "header"),
])
async def test_browser_business_requests_choose_current_session_and_keep_stream_headers(cookie_value, explicit, expected):
    called = []
    def upstream(req):
        called.append(req)
        ident = verify_identity(req.headers[IDENTITY_HEADER], "runtime", req.method, req.url.path, req.url.query,
                                key=KEY)
        assert ident["user_id"] == expected
        assert req.headers["cookie"] == "NEXT_LOCALE=en"
        assert req.url.raw_path == b"/api/agent/run?cursor=a%2Fb"
        return httpx.Response(200, headers={"content-type": "text/event-stream", "run_id": "run"},
                              stream=httpx.ByteStream(b"data: first\n\ndata: last\n\n"))
    jar = {"NEXT_LOCALE": "en"}
    if cookie_value:
        jar[ACCESS] = token("legacy")
    if cookie_value in {"scoped", "signed_out", "missing_current"}:
        jar[SCOPE] = GEN
        if cookie_value != "missing_current":
            jar[ACCESS + "_" + GEN] = token("scoped")
    if cookie_value == "signed_out":
        jar[SIGNED_OUT + "_" + GEN] = "1"
    headers = {"Authorization": "Bearer " + token("header")} if explicit else {}
    async with edge(upstream) as client:
        client.cookies.update(jar)
        result = await client.post("/_web/api/agent/run?cursor=a%2Fb", headers=headers)
    if expected:
        assert result.status_code == 200 and result.content == b"data: first\n\ndata: last\n\n"
        assert result.headers["run_id"] == "run"
    else:
        assert result.status_code == 401 and not called


@pytest.mark.parametrize("origin,site,scope,has_secret,expected", [
    (ORIGIN, "same-origin", GEN, True, 200),
    (ORIGIN, None, "", True, 200),
    (ORIGIN, "same-origin", GEN, False, 204),
    (ORIGIN, "same-origin", "cas-" + GEN, True, 204),
    (ORIGIN, "cross-site", GEN, True, 403),
    ("http://web.test:3000", "same-origin", GEN, True, 403),
    ("https://web.test", "same-origin", GEN, True, 403),
    ("https://other.test:3000", None, GEN, True, 403),
    (None, None, GEN, True, 403),
])
async def test_refresh_only_forwards_cookie_credential_on_matching_public_origin(origin, site, scope, has_secret, expected):
    requests = []
    access = token()
    def upstream(req):
        requests.append(req)
        assert req.headers["authorization"] == "Bearer " + access
        assert json.loads(req.content) == {"refresh_token": "cookie-secret"}
        assert req.headers["x-refresh-request-id"] == "request-123"
        assert "cookie-secret" not in req.headers.get("cookie", "")
        return httpx.Response(200, json={"data": {"session": session()}})
    async with edge(upstream) as client:
        suffix = "_" + scope if scope else ""
        client.cookies.update({SCOPE: scope, ACCESS + suffix: access})
        if has_secret:
            client.cookies.set(REFRESH + suffix, "cookie-secret")
        headers = {"authorization": "caller-credential", "x-refresh-request-id": "request-123",
                   "x-forwarded-host": "other.test:3000", "x-forwarded-proto": "http"}
        if origin:
            headers["origin"] = origin
        if site:
            headers["sec-fetch-site"] = site
        result = await client.post(WEB + "refresh_token", headers=headers, json={"refresh_token": "caller-secret"})
    assert result.status_code == expected and result.headers["cache-control"] == "no-store"
    assert bool(requests) == (expected == 200)
    if expected != 200:
        assert result.content == b""


@pytest.mark.parametrize("scheme,host,origin,expected", [
    ("https", "portal.test", "https://portal.test", 200),
    ("https", "portal.test:443", "https://portal.test", 200),
    ("https", "portal.test", "https://portal.test:443", 200),
    ("http", "portal.test:80", "http://portal.test", 200),
    ("http", "portal.test", "http://portal.test:80", 200),
    ("https", "[2001:db8::1]:443", "https://[2001:db8::1]", 200),
    ("https", "PORTAL.test", "https://portal.test", 200),
    ("http", "192.0.2.1:3000", "http://192.0.2.1:3000", 200),
    ("http", "192.0.2.1:30000", "http://192.0.2.1:30000", 200),
    ("https", "192.0.2.1:3000", "https://192.0.2.1:3000", 200),
    ("https", "192.0.2.1:30000", "https://192.0.2.1:30000", 200),
    ("https", "portal.test", "https://portal.test:8443", 403),
    ("https", "portal.test:8443", "https://portal.test", 403),
    ("http", "192.0.2.1:30000", "http://192.0.2.1:3000", 403),
    ("https", "192.0.2.1:3000", "https://192.0.2.1:30000", 403),
    ("https", "192.0.2.1:30013", "https://192.0.2.1:30013", 403),
    ("https", "portal.test", "http://portal.test:443", 403),
    ("https", "portal.test", "https://other.test", 403),
])
async def test_browser_refresh_requires_the_same_web_entry_port(scheme, host, origin, expected):
    def upstream(request):
        assert expected == 200
        assert json.loads(request.content) == {"refresh_token": "cookie-secret"}
        return httpx.Response(200, json={"data": {"session": session()}})

    # The reverse proxy preserves the public Host on its HTTP hop to Gateway.
    async with edge(upstream, base_url="http://gateway.test:5013", web_scheme=scheme) as client:
        client.cookies.set(REFRESH, "cookie-secret")
        response = await client.post(WEB + "refresh_token", headers={"host": host, "origin": origin})
    assert response.status_code == expected
    assert response.headers["cache-control"] == "no-store"


async def test_native_refresh_uses_caller_body_and_does_not_emit_browser_cookies():
    body = {"refresh_token": "native-refresh"}
    def upstream(req):
        assert json.loads(req.content) == body and req.headers["authorization"] == "Bearer native"
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps({"data": {"session": session()}}).encode()),
                              headers={"content-type": "application/json"})
    async with edge(upstream) as client:
        result = await client.post(NATIVE + "refresh_token", headers={"authorization": "Bearer native"}, json=body)
    assert result.status_code == 200 and "access_token" in result.json()["data"]["session"]
    assert "set-cookie" not in result.headers


@pytest.mark.parametrize("bad", [
    {"access_token": "do-not-reflect"}, {"data": {}}, {"data": {"session": "bad"}},
    {"data": {"session": {"access_token": "do-not-reflect", "expires_at": "unknown"}}},
    {"data": {"session": session(), "other": [{"refresh_token": "do-not-reflect"}]}},
    b"malformed-do-not-reflect",
])
async def test_unexpected_login_envelopes_never_reach_the_browser(bad):
    def upstream(req):
        if isinstance(bad, bytes):
            return httpx.Response(200, content=bad, headers={"content-type": "application/json"})
        return httpx.Response(200, json=bad)
    async with edge(upstream) as client:
        result = await client.post(WEB + "signin")
    assert result.status_code == 502
    assert "do-not-reflect" not in result.text and "set-cookie" not in result.headers


async def test_signup_can_complete_without_starting_a_session():
    payload = {"data": {"user": {"id": "new"}, "session": None}}
    async with edge(lambda req: httpx.Response(200, json=payload)) as client:
        result = await client.post(WEB + "signup")
    assert result.status_code == 200 and result.json() == payload and "set-cookie" not in result.headers


@pytest.mark.parametrize("legacy", [False, True])
def test_delayed_renewal_and_logout_cannot_restore_a_session_or_replace_new_login(legacy):
    from starlette.responses import Response

    settings = GatewaySettings()
    jar = {}
    def apply(response):
        for name, item in cookies(httpx.Response(200, headers=response.raw_headers)).items():
            if item["max-age"] == "0":
                jar.pop(name, None)
            else:
                jar[name] = item.value
    first = BrowserSession(jar, settings)
    login = Response()
    first.save(login, session(), renew=legacy)
    apply(login)
    old = BrowserSession(jar.copy(), settings)
    renew, logout = Response(), Response()
    old.save(renew, session(), renew=True)
    old.logout(logout)
    apply(logout)
    apply(renew)
    assert not BrowserSession(jar, settings).read(ACCESS)
    second = Response()
    old.save(second, session("second"))
    apply(second)
    expected = BrowserSession(jar, settings).read(ACCESS)
    apply(renew)
    apply(logout)
    assert expected and BrowserSession(jar, settings).read(ACCESS) == expected


@pytest.mark.parametrize("mode,setting,scheme,secure", [
    ("disabled", "false", "http", False), ("disabled", "true", "http", True),
    ("custom", "false", "https", True), ("self-signed", "false", "https", True),
])
def test_transport_configuration(mode, setting, scheme, secure):
    settings = load_settings({"NEXENT_HTTPS_MODE": mode, "NEXENT_AUTH_COOKIE_SECURE": setting,
                              "NEXT_PUBLIC_BASE_PATH": "/nexent"})
    assert (settings.web_scheme, settings.auth_cookie_secure, settings.web_base_path) == (scheme, secure, "/nexent")


async def test_more_specific_cookie_path_precedes_a_root_cookie_with_the_same_name():
    def upstream(req):
        ident = verify_identity(req.headers[IDENTITY_HEADER], "runtime", req.method, req.url.path, req.url.query, key=KEY)
        assert ident["user_id"] == "subpath" and req.headers["cookie"] == "NEXT_LOCALE=en"
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"))
    other = "b" * 32
    header = (f"{SCOPE}={GEN}; {SCOPE}={other}; {ACCESS}_{GEN}={token('subpath')}; "
              f"{ACCESS}_{other}={token('root')}; NEXT_LOCALE=en; NEXT_LOCALE=zh")
    async with edge(upstream, web_base_path="/nexent") as client:
        response = await client.post("/_web/api/agent/run", headers={"cookie": header})
    assert response.status_code == 200


async def test_oauth_redirects_pending_cookie_completion_and_failure():
    sessions = []
    def upstream(req):
        operation = req.url.path.removeprefix(NATIVE)
        if operation == "oauth/callback":
            if "error" in req.url.params:
                return httpx.Response(400, json={"data": {"oauth_error": "cancelled", "oauth_error_description": "a & b"}})
            if "new" in req.url.params:
                return httpx.Response(200, json={"data": {"pending_token": "one-time", "requires_account_completion": True}})
            return httpx.Response(200, json={"data": {"session": session()}})
        sessions.append(req.headers.get("x-oauth-pending-token"))
        if operation == "oauth/pending":
            return httpx.Response(200, json={"data": {"provider": "configured"}})
        return httpx.Response(200, json={"data": {"session": session(refresh_token="")}})
    async with edge(upstream, web_base_path="/nexent") as client:
        callback = await client.get(WEB + "oauth/callback?new=1", cookies={"NEXT_LOCALE": "en"})
        assert callback.status_code == 302 and callback.headers["location"] == "/nexent/en/oauth/complete"
        pending_cookie = cookies(callback)[OAUTH_PENDING]
        assert pending_cookie.value == "one-time" and pending_cookie["max-age"] == "600"
        assert pending_cookie["httponly"] and pending_cookie["path"] == "/nexent"
        headers = {"cookie": OAUTH_PENDING + "=one-time", "x-oauth-pending-token": "caller-value"}
        pending = await client.get(WEB + "oauth/pending", headers=headers)
        assert pending.status_code == 200 and pending.json()["data"]["provider"] == "configured"
        complete = await client.post(WEB + "oauth/complete", headers=headers)
        assert cookies(complete)[OAUTH_PENDING]["max-age"] == "0"
        assert "access_token" not in complete.text and sessions == ["one-time", "one-time"]
        success = await client.get(WEB + "oauth/callback")
        assert success.headers["location"] == "/nexent/"
        error = await client.get(WEB + "oauth/callback?error=1")
        assert error.headers["location"] == "/nexent/?oauth_error=cancelled&oauth_error_description=a+%26+b"


async def test_cas_callbacks_preserve_redirect_html_and_account_scope():
    def upstream(req):
        path = req.url.path.removeprefix(NATIVE)
        if path in {"cas/login", "cas/renew"}:
            return httpx.Response(302, headers={"location": "https://identity.test/login"})
        if path == "cas/config":
            return httpx.Response(200, json={"data": {"enabled": True}})
        if req.method == "POST":
            return httpx.Response(200, json={"data": {"revoked": 1}})
        if "inactive" in req.url.params:
            return httpx.Response(200, html="<script>cas-renew-failed</script>")
        subject = "other" if "other" in req.url.params else "first"
        return httpx.Response(200, json={"data": {"session": session(subject, refresh_token=""),
                                                  "redirect_url": "/zh/newchat"}})
    async with edge(upstream) as client:
        login = await client.get(WEB + "cas/login")
        assert login.headers["location"] == "https://identity.test/login"
        callback = await client.get(WEB + "cas/callback")
        assert callback.headers["location"] == "/zh/newchat"
        scope = cookies(callback)[SCOPE].value
        assert scope.startswith("cas-") and cookies(callback)[SCOPE]["max-age"] == str(400 * 86400)
        assert cookies(callback)[REFRESH + "_" + scope]["max-age"] == "0"
        renewal = await client.get(WEB + "cas/renew_callback")
        assert renewal.status_code == 200 and "cas-renew-success" in renewal.text and "window.location.origin" in renewal.text
        assert SCOPE not in cookies(renewal)
        denied = await client.get(WEB + "cas/renew_callback?other=yes")
        assert denied.status_code == 409 and not denied.headers.get_list("set-cookie")
        inactive = await client.get(WEB + "cas/renew_callback?inactive=true")
        assert inactive.status_code == 200 and "cas-renew-failed" in inactive.text
        assert (await client.get(WEB + "cas/renew")).headers["location"] == "https://identity.test/login"
        assert (await client.get(WEB + "cas/config")).json()["data"]["enabled"]
        for endpoint in ("cas/callback", "cas/logout_callback"):
            assert (await client.post(WEB + endpoint)).json()["data"]["revoked"] == 1


async def test_logout_revoke_and_oauth_link_keep_redirects_and_clear_credentials():
    def upstream(req):
        if req.url.path.endswith("/link"):
            return httpx.Response(302, headers={"location": "https://provider.test/link"})
        return httpx.Response(200, json={"message": "ok", "data": {"cas_logout_url": "https://identity.test/logout"}})
    async with edge(upstream) as client:
        headers = {"cookie": f"{SCOPE}={GEN}; {ACCESS}_{GEN}={token()}; nexent_can_refresh=1"}
        link = await client.get(WEB + "oauth/link", headers=headers)
        assert link.headers["location"] == "https://provider.test/link"
        for endpoint in ("logout", "revoke"):
            response = await client.post(WEB + endpoint, headers=headers)
            jar = cookies(response)
            assert jar[ACCESS + "_" + GEN]["max-age"] == "0" and jar[REFRESH + "_" + GEN]["max-age"] == "0"
            assert jar[SIGNED_OUT + "_" + GEN].value == "1" and SCOPE not in jar
            assert jar["nexent_can_refresh"]["max-age"] == "0" and jar[OAUTH_PENDING]["max-age"] == "0"
            assert response.json()["data"]["cas_logout_url"] == "https://identity.test/logout"


async def test_reserved_paths_and_northbound_keep_their_own_policies():
    def upstream(req):
        ident = verify_identity(req.headers[IDENTITY_HEADER], "management", req.method, req.url.path, req.url.query, key=KEY)
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(ident).encode()))
    async with edge(upstream) as client:
        client.cookies.update({ACCESS: token(), SCOPE: GEN, ACCESS + "_" + GEN: token()})
        for path in ("/_web/api/health/live", "/_web/api/nb/v1/health", "/_web/api/_web/api/user/signin",
                     "/_web/api/internal/identity/resolve", "/_web/api/not-registered"):
            assert (await client.get(path)).status_code == 404
        assert (await client.get("/_web/api/user/signin")).status_code == 404
        for base in ("/nb/", "/api/nb/"):
            assert (await client.get(base + "v1/health")).json() is None
            assert (await client.get(base + "v1/agents")).status_code == 401
            assert (await client.get(base + "v1/agents", headers={"authorization": "Bearer native-key"})).json()["kind"] == "api_key"


def test_voice_upgrade_uses_signed_browser_identity_and_preserves_query(monkeypatch):
    from gateway import application
    from starlette.websockets import WebSocketDisconnect

    calls = []
    async def bridge(ws, url, headers):
        forwarded = dict(headers)
        claims = verify_identity(forwarded[IDENTITY_HEADER], "runtime", "GET", "/api/voice/stt/ws", b"k=a%2Fb", key=KEY)
        calls.append((claims["user_id"], url, forwarded["authorization"]))
        assert "cookie" not in forwarded
        await ws.accept()
        await ws.send_text("voice-ok")
        await ws.close()

    monkeypatch.setattr(application, "forward_websocket", bridge)
    app = create_gateway_app(settings=GatewaySettings(jwt_secret=KEY, signing_secret=KEY), identity_lookup=principal)
    current = token()
    with TestClient(app) as client:
        with client.websocket_connect("/_web/api/voice/stt/ws?k=a%2Fb",
                                      headers={"cookie": f"{SCOPE}={GEN}; {ACCESS}_{GEN}={current}"}) as ws:
            assert ws.receive_text() == "voice-ok"
        with pytest.raises(WebSocketDisconnect) as error:
            with client.websocket_connect("/_web/api/voice/stt/ws"):
                pass
        assert error.value.code == 1008
    assert calls == [("first", "ws://localhost:5014/api/voice/stt/ws?k=a%2Fb", "Bearer " + current)]


async def test_branding_read_allowlist_and_write_credential_policy():
    def upstream(req):
        identity = verify_identity(req.headers[IDENTITY_HEADER], "management", req.method, req.url.path, req.url.query, key=KEY)
        assert identity is None if req.method in {"GET", "HEAD"} else identity["kind"] == "session"
        return httpx.Response(200, stream=httpx.ByteStream(b""))
    base = "/api/web_branding/assets/"
    async with edge(upstream) as client:
        for asset in ("modelengine-logo.png", "modelengine-logo2.png", "home-logo.png", "home-logo.jpg",
                      "browser-tab-logo.png", "browser-tab-logo.jpg", "locales/zh/custom.json", "locales/en/custom.json"):
            for method in ("GET", "HEAD"):
                assert (await client.request(method, base + asset)).status_code == 200
        assert (await client.get(base + "private")).status_code == 404
        assert (await client.post(base + "home-logo.jpg")).status_code == 404
        forbidden = await client.post("/_web/api/config/project-config")
        assert forbidden.status_code == 403 and forbidden.json() == {"message": "Super admin access required"}
        assert (await client.post("/_web/api/config/project-config", headers={"authorization": "Bearer " + token()})).status_code == 200
