# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Browser credential selection and cookie lifetimes, shared by HTTP and WebSocket."""

import re
import secrets
import time
from urllib.parse import unquote

import jwt

from permission.identity.token_codec import decode_lifetime

ACCESS = "nexent_access_token"
REFRESH = "nexent_refresh_token"
EXPIRY = "nexent_token_expires_at"
SCOPE = "nexent_session_scope"
SIGNED_OUT = "nexent_signed_out"
OAUTH_PENDING = "nexent_oauth_pending"
_SCOPE = re.compile(r"(?:cas-)?[a-f0-9]{32}")
_WEEK = 7 * 86400


def valid_cookie_token(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[!-~]+", value))


class BrowserSession:
    def __init__(self, cookies, settings):
        self.cookies = cookies
        self.settings = settings
        scope = cookies.get(SCOPE, "")
        self.scope = scope if _SCOPE.fullmatch(scope) else ""

    @classmethod
    def from_request(cls, connection, settings):
        # Browsers send the most specific Path first. Keep that cookie when an
        # upgraded subpath deployment also receives an older root-path cookie.
        cookies = {}
        for header in connection.headers.getlist("cookie"):
            for entry in header.split(";"):
                key, separator, value = entry.strip().partition("=")
                if separator and key not in cookies:
                    cookies[key] = unquote(value.strip('"'))
        return cls(cookies, settings)

    def read(self, name):
        suffix = "_" + self.scope if self.scope else ""
        if self.cookies.get(SIGNED_OUT + suffix):
            return None
        value = self.cookies.get(name + suffix)
        return value if valid_cookie_token(value) else None

    def cookie(self, response, name, value, age, scope=""):
        response.set_cookie(
            name + ("_" + scope if scope else ""), value, max_age=age,
            path=self.settings.web_base_path or "/", secure=self.settings.auth_cookie_secure,
            httponly=name in {ACCESS, REFRESH, OAUTH_PENDING}, samesite="lax",
        )

    def expire_credentials(self, response):
        for name in (ACCESS, REFRESH, EXPIRY):
            self.cookie(response, name, "", 0, self.scope)

    def logout(self, response):
        self.expire_credentials(response)
        self.cookie(response, SIGNED_OUT, "1", _WEEK, self.scope)
        self.cookie(response, OAUTH_PENDING, "", 0)

    def save(self, response, session, *, renew=False, cas=False):
        scope = self.scope
        if not renew:
            self.expire_credentials(response)
            if scope:
                self.cookie(response, SIGNED_OUT, "", 0, scope)
            scope = ("cas-" if cas else "") + secrets.token_hex(16)
            self.cookie(response, SCOPE, scope, 400 * 86400 if cas else _WEEK)
        now = int(time.time())
        expiry = session.get("expires_at")
        age = max(0, expiry - now) if expiry is not None else session["expires_in_seconds"]
        self.cookie(response, ACCESS, session["access_token"], age, scope)
        refresh_age = max(0, session.get("refresh_expires_at", 0) - now) if session.get("refresh_token") else 0
        self.cookie(response, REFRESH, session["refresh_token"] if refresh_age else "", refresh_age, scope)
        if expiry is not None:
            self.cookie(response, EXPIRY, str(expiry), age, scope)

    def can_renew_cas(self, session):
        if not self.scope:
            return not self.cookies.get(SIGNED_OUT)
        if not self.scope.startswith("cas-") or not self.read(ACCESS):
            return False
        # Expired access tokens can identify a renewal, but never grant access.
        try:
            old = decode_lifetime(self.read(ACCESS), key=self.settings.jwt_secret)
            new = decode_lifetime(session["access_token"], key=self.settings.jwt_secret)
        except (jwt.InvalidTokenError, ValueError, TypeError):
            return False
        return bool(old.get("sub")) and old["sub"] == new.get("sub")
