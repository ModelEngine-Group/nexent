# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""FA-based memory extraction module for extracting and storing memory items from final answers."""

from __future__ import annotations

from dataclasses import dataclass

from contracts.agentos import ChatMessage, ChatOptions
from infrastructure.memory.extraction import ExtractionResult as ExtractionResult, FaMemoryExtractor as FaMemoryExtractor
from management.services.model.runtime_api import invoke_chat_messages


@dataclass(frozen=True)
class AgentOSMemoryExtractionModel:
    model_id: int
    user_id: str
    tenant_id: str

    async def chat(self, messages: list[dict]) -> str:
        return await invoke_chat_messages(
            model_id=self.model_id,
            user_id=self.user_id,
            tenant_id=self.tenant_id,
            messages=[ChatMessage.model_validate(message) for message in messages],
            options=ChatOptions(temperature=0.1, top_p=0.9),
        )
