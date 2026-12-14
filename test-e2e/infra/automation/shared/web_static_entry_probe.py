# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Observation-only ASGI wrapper for the test-owned upstream service in the static Web Case."""

import json
import os
from pathlib import Path
from uuid import uuid4

from uvicorn.importer import import_from_string


def observed_app():
    """Load the regular upstream ASGI application inside the isolated test deployment."""
    application = import_from_string(os.environ["WEB_STATIC_OBSERVED_APP"])
    if os.environ.get("WEB_STATIC_APP_FACTORY") == "1":
        application = application()
    journal = Path(os.environ["WEB_STATIC_PROBE_JOURNAL"])
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.touch(exist_ok=True)

    def record(event, request, path):
        entry = json.dumps({"event": event, "request": request, "path": path})
        with journal.open("a", encoding="utf-8") as stream:
            stream.write(entry + "\n")

    async def observe(scope, receive, send):
        if scope["type"] != "http":
            return await application(scope, receive, send)
        path = scope.get("path", "")
        request = uuid4().hex
        streaming = False
        if path.endswith("/file/storage") and scope["method"] == "POST":
            record("upload", request, path)
        if path.endswith("/user/refresh_token"):
            record("refresh", request, path)

        async def output(message):
            nonlocal streaming
            if message["type"] == "http.response.start":
                content = dict(message.get("headers", ())).get(b"content-type", b"")
                if content.lower().startswith(b"text/event-stream"):
                    streaming = True
                    record("open", request, path)
            await send(message)

        try:
            await application(scope, receive, output)
        finally:
            if streaming:
                record("close", request, path)

    return observe


def voice_provider_app():
    """A reusable external STT fixture; each connection gets its own tagged transcript."""
    import re
    from aiohttp import web
    from shared.runtime_scaling_voice_fixture import serve_stt

    token = os.environ["WEB_STATIC_VOICE_TOKEN"]

    async def stt(request):
        turn = request.match_info["turn"]
        if not re.fullmatch(r"d3-[a-f0-9]{12}", turn) or request.headers.get("Authorization") != "Bearer " + token:
            raise web.HTTPUnauthorized()
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        try:
            await serve_stt(socket, token, turn, {"session": turn, "frames": 0})
        finally:
            await socket.close()
        return socket

    application = web.Application()
    application.router.add_get("/test-voice/stt/{turn}", stt)
    return application
