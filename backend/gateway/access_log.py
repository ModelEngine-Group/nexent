# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Provide the matched operation to Uvicorn without logging raw request targets."""

import logging
import re
from contextvars import ContextVar
from time import monotonic
from uuid import uuid4


request_log_context = ContextVar("gateway_request_log_context", default=None)


def request_context(path, headers):
    identifier = headers.get(b"x-request-id", b"")
    if not re.fullmatch(rb"[a-zA-Z0-9-]{1,64}", identifier):
        identifier = uuid4().hex.encode()
    return path, identifier.decode("ascii"), monotonic()


class GatewayAccessFilter(logging.Filter):
    def filter(self, record):
        http = record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5
        websocket = (isinstance(record.msg, str) and '"WebSocket %s"' in record.msg
                     and isinstance(record.args, tuple) and len(record.args) >= 2)
        if http or websocket:
            context = request_log_context.get()
            args = list(record.args)
            args[2 if http else 1] = context[0] if context else "/[unregistered]"
            record.args = tuple(args)
            record.gateway_request_id = "-"
            record.gateway_elapsed_ms = "-"
            if context:
                _, identifier, started = context
                record.gateway_request_id = identifier
                record.gateway_elapsed_ms = f"{(monotonic() - started) * 1000:.0f}"
                record.msg += f" request_id={identifier} elapsed_ms={record.gateway_elapsed_ms}"
        return True
