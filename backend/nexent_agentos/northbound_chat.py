# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Northbound chat API and signed Management handoff payloads."""

from typing import Literal

from pydantic import BaseModel, Field, JsonValue

from nexent_agentos.protocol import PreparedConversationIngress, RunSpecModel
from nexent_agentos.settings import ToolParamsRequest


class NorthboundChatRequest(BaseModel):
    conversation_id: int | None = None
    agent_name: str
    query: str
    attachments: list[JsonValue] | None = None
    model_id: int | None = None
    metadata: dict[str, JsonValue] | None = None
    meta_data: dict[str, JsonValue] | None = None
    tool_params: ToolParamsRequest | None = None
    final_answer_mode: Literal["complete", "delta"] = "complete"
    stream_cursor: bool = False
    replay_cursor: str | None = Field(default=None, max_length=64)


class NorthboundChatPreparation(RunSpecModel):
    chat: NorthboundChatRequest
    idempotency_key: str | None = None


class NorthboundPreparedChat(RunSpecModel):
    conversation: PreparedConversationIngress
    reservation_key: str


class NorthboundChatAudit(RunSpecModel):
    operation: Literal["run_chat", "stop_chat_stream"]
    conversation_id: int
    token_id: int | None = None
    metadata: JsonValue = None
    reservation_key: str | None = None
    accepted: bool = True
