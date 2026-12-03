# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reject unknown exposures before CORS, credential lookup or upstream work."""

from starlette.responses import JSONResponse

from gateway.access_log import request_context, request_log_context
from gateway.exposure.registry import valid_path
from gateway.identity.protocol import DELEGATION_PATH
from gateway.proxy.browser_auth import AUTH_PATHS


class ExposureMiddleware:
    def __init__(self, app, *, registry):
        self.app, self.registry = app, registry

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope.get("method", "GET")
        if path.startswith("/_web/api/"):
            raw = scope.get("raw_path", path.encode())
            if (raw.startswith(b"/_web/api/") and valid_path(path, raw)
                    and not path.startswith("/_web/api/nb/")):
                path = path.removeprefix("/_web")
                raw = raw.removeprefix(b"/_web")
                scope = {**scope, "path": path, "raw_path": raw, "gateway.browser": True}
        local = scope["type"] == "http" and (
            method == "GET" and path in {"/health/live", "/health/ready"}
            or method == "POST" and path == DELEGATION_PATH)
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        if method == "OPTIONS" and b"origin" in headers and b"access-control-request-method" in headers:
            method = headers[b"access-control-request-method"].decode("latin-1")
        match = self.registry.match(method, path, transport="websocket" if scope["type"] == "websocket" else "http",
                                    raw_path=scope.get("raw_path"))
        if match and scope.get("gateway.browser") and match.path in AUTH_PATHS and path.endswith("/"):
            # Forward credential-bearing requests to the canonical operation without an upstream redirect.
            path = path.rstrip("/")
            scope = {**scope, "path": path, "raw_path": scope["raw_path"].rstrip(b"/")}
        local = local and scope.get("raw_path", path.encode()) == path.encode()
        template = match.path if match else (path if local else "/[unregistered]")
        token = request_log_context.set(request_context(template, headers))
        try:
            if local or match:
                scope["gateway.exposure"] = match
                return await self.app(scope, receive, send)
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1008})
            await JSONResponse({"detail": "Not found"}, status_code=404)(scope, receive, send)
        finally:
            request_log_context.reset(token)
