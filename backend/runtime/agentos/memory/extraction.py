# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""FA-based memory extraction module for extracting and storing memory items from final answers."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field

from contracts.constants.environment import PROVIDER_REQUEST_TIMEOUT_SECONDS
from nexent.memory.length import AGENT_MEMORY_MAX_CHARS, AGENT_MEMORY_TARGET_CHARS
from nexent.core.agents.prompt.memory import compose_memory_prompt, load_memory_template
from nexent.memory.models import MemoryLayer, MemoryType

logger = logging.getLogger("fa_memory_extractor")


@dataclass
class ExtractionResult:
    items: list[dict] = field(default_factory=list)
    reason: str = ""


class FaMemoryExtractor:
    MAX_INPUT_CHARS = 8000

    def __init__(
        self,
        *,
        tenant_id: str,
        user_id: str,
        agent_id: str,
        conversation_id: str,
        language: str = "en",
        memory_service=None,
        model_client=None,
    ):
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.agent_id = agent_id
        self.conversation_id = conversation_id
        self.language = language
        self.memory_service = memory_service
        self.model_client = model_client

    def _load_prompt(self) -> dict:
        return load_memory_template("memory_extraction")

    def _build_messages(self, final_answer: str, user_query: str = "", *, turn_time: str | None = None) -> list[dict]:
        prompt = compose_memory_prompt(
            "memory_extraction",
            {
                "final_answer": final_answer, "user_query": user_query, "turn_time": turn_time or "unknown",
            },
        )
        return [
            {"role": "system", "content": prompt.system},
            {"role": "user", "content": prompt.user},
        ]

    @staticmethod
    def _parse_items(raw: str) -> list[str]:
        if "<no-memory/>" in raw:
            return []
        matches = re.findall(r"<memory-item>(.*?)</memory-item>", raw, re.DOTALL)
        return [m.strip() for m in matches if m.strip()]

    async def select_items(
        self, final_answer: str, user_query: str = "", *, turn_time: str | None = None,
        shorten: bool = True,
    ) -> list[str]:
        messages = self._build_messages(final_answer[: self.MAX_INPUT_CHARS], user_query=user_query,
                                        turn_time=turn_time)
        items = self._parse_items(await self.model_client.chat(messages))
        if not shorten:
            return items
        accepted = [item for item in items if len(item) <= AGENT_MEMORY_MAX_CHARS]
        revised = await self.shorten_items(
            [item for item in items if len(item) > AGENT_MEMORY_MAX_CHARS], turn_time=turn_time,
        )
        return accepted + revised

    async def shorten_items(
        self, items: list[str], *, deadline: float | None = None, turn_time: str | None = None,
    ) -> list[str]:
        loop = asyncio.get_running_loop()
        cutoff = loop.time() + PROVIDER_REQUEST_TIMEOUT_SECONDS
        if deadline is not None:
            cutoff = min(cutoff, deadline)
        template = self._load_prompt() if items else {}
        accepted = []
        for item in items:
            if loop.time() >= cutoff:
                break
            retry = template["retry"].format(
                content=item, max_chars=AGENT_MEMORY_TARGET_CHARS, turn_time=turn_time or "unknown",
            )
            try:
                async with asyncio.timeout_at(cutoff):
                    revised = self._parse_items(await self.model_client.chat([
                        {"role": "system", "content": template["system"]},
                        {"role": "user", "content": retry},
                    ]))
            except TimeoutError:
                logger.warning("Agent memory shortening budget expired")
                break
            except Exception as exc:
                logger.warning("Agent memory shortening failed: %s", type(exc).__name__)
                continue
            within_limit = [value for value in revised if len(value) <= AGENT_MEMORY_MAX_CHARS]
            if not within_limit or len(within_limit) != len(revised):
                logger.warning("Agent memory shortening left an unaccepted item")
            accepted.extend(within_limit)
        return accepted

    async def store_item(self, item: str):
        return await self.memory_service.store_memory(
            content=item, tenant_id=self.tenant_id, user_id=self.user_id, agent_id=self.agent_id,
            conversation_id=self.conversation_id, layer=MemoryLayer.AGENT, memory_type=MemoryType.SHORT_TERM,
        )

    async def _store_items(self, items: list[str]) -> list[dict]:
        results: list[dict] = []
        for item in items:
            try:
                result = await self.store_item(item)
                results.append({
                    "content": item,
                    "memory_id": result.memory_id,
                    "event": result.event,
                })
            except Exception:
                logger.warning("Failed to store memory item: %s", item, exc_info=True)
        return results

    async def extract_and_store(
        self,
        final_answer_text: str,
        user_query: str = "",
    ) -> ExtractionResult:
        if not final_answer_text or not final_answer_text.strip():
            return ExtractionResult(items=[], reason="empty_final_answer")

        if not self.model_client:
            return ExtractionResult(items=[], reason="no_llm_configured")

        try:
            parsed = await self.select_items(final_answer_text, user_query)
        except Exception:
            logger.error("LLM call failed during memory extraction", exc_info=True)
            return ExtractionResult(items=[], reason="llm_error")

        if not parsed:
            return ExtractionResult(items=[], reason="no_items")

        stored = await self._store_items(parsed)
        return ExtractionResult(items=stored, reason="ok")
