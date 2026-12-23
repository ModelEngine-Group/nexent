# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared public-entry policy; business authorization stays in each service."""

import re

PASSWORD_CHANGE_REQUIRED = "PASSWORD_CHANGE_REQUIRED"
_PASSWORD_CHANGE_ALLOWED = {
    ("POST", "/user/signin"),
    ("POST", "/user/refresh_token"),
    ("POST", "/user/logout"),
    ("GET", "/user/current_user_info"),
    ("GET", "/user/current_user_id"),
    ("PUT", "/user/password"),
}


def allows_pending_password_change(method: str, path: str) -> bool:
    return (method, canonical_path(path)) in _PASSWORD_CHANGE_ALLOWED

_BRANDING_READS = frozenset("/web_branding/assets/" + name for name in (
    "modelengine-logo.png", "modelengine-logo2.png", "browser-tab-logo.png", "browser-tab-logo.jpg",
    "home-logo.png", "home-logo.jpg", "locales/zh/custom.json", "locales/en/custom.json",
))

_PUBLIC = {
    "POST": {"/user/signup", "/user/signin", "/user/refresh_token", "/user/logout",
             "/user/oauth/complete", "/user/cas/callback", "/user/cas/logout_callback"},
    "GET": {"/user/service_health", "/user/oauth/config", "/user/oauth/providers",
            "/user/oauth/authorize", "/user/oauth/callback", "/user/oauth/pending",
            "/user/cas/config", "/user/cas/login", "/user/cas/callback", "/user/cas/renew",
            "/user/cas/renew_callback", "/nb/v1/health", "/nb/v1/file/fetch",
            "/user/current_user_info", "/tenant_config/deployment_version"},
}


def canonical_path(path: str) -> str:
    return path[4:] if path.startswith("/api/") else path


def is_agent_card_request(method: str, path: str) -> bool:
    return method == "GET" and bool(re.fullmatch(r"/nb/a2a/[^/]+/\.well-known/agent-card\.json", canonical_path(path)))


def is_public_request(method: str, path: str) -> bool:
    if is_agent_card_request(method, path):
        return True
    path = canonical_path(path)
    if method in {"GET", "HEAD"} and path in _BRANDING_READS:
        return True
    if path in _PUBLIC.get(method, set()):
        return True
    return method == "GET" and bool(re.fullmatch(r"/share/[^/]+(?:/assets/[^/]+/(?:download|preview))?", path))
