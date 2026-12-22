# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Supply the host configuration for signed Runtime callbacks."""

from fastapi import HTTPException
from fastapi.routing import APIRoute

from agentos.errors import ConversationRunError
from contracts.constants import environment
from agentos.callbacks import read_agentos_callback as read_callback


async def read_agentos_callback(request, operation, schema, *, max_bytes=1024):
    return await read_callback(request, operation, schema, secret=environment.JWT_SECRET, max_bytes=max_bytes)


def conversation_http_error(error: ConversationRunError) -> HTTPException:
    headers = {}
    if error.already_active:
        headers["X-Stream-Status"] = "conflict"
    if error.claimed_run_id is not None:
        headers.update({"X-AgentOS-Run-ID": error.claimed_run_id, "Cache-Control": "no-store"})
    return HTTPException(status_code=error.status_code, detail=error.detail, headers=headers or None)


class ConversationIngressRoute(APIRoute):
    """Translate conversation rejections at signed callback endpoints."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def ingress(request):
            try:
                return await handler(request)
            except ConversationRunError as exc:
                raise conversation_http_error(exc) from exc

        return ingress
