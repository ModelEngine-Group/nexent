# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Supply the host configuration for signed Runtime callbacks."""

from contracts.constants import environment
from nexent_agentos.callbacks import read_agentos_callback as read_callback


async def read_agentos_callback(request, operation, schema, *, max_bytes=1024):
    return await read_callback(request, operation, schema, secret=environment.JWT_SECRET, max_bytes=max_bytes)
