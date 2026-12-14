# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Body-bound Runtime and Management messages for inbound A2A."""

from pydantic import JsonValue

from nexent_agentos.protocol import PreparedEphemeralRun, RunSpecModel


class NorthboundA2APrepare(RunSpecModel):
    endpoint_id: str
    message: dict[str, JsonValue]
    token_id: int | None = None
    streaming: bool = False


class NorthboundA2APrepared(RunSpecModel):
    snapshot: PreparedEphemeralRun | None = None
    error: str | None = None
    task_id: str | None
    context_id: str | None
    is_complex: bool


class NorthboundA2ATask(RunSpecModel):
    endpoint_id: str
    task_id: str


class NorthboundA2AResult(RunSpecModel):
    endpoint_id: str
    task_id: str | None
    text: str
    failed: bool = False
