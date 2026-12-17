# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""FA-based memory extraction module for extracting and storing memory items from final answers."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from nexent.core.agents.prompt.memory import compose_memory_prompt, load_memory_template
from nexent.memory.models import MemoryLayer, MemoryType

logger = logging.getLogger("fa_memory_extractor")


@dataclass
class ExtractionResult:
    items: list[dict] = field(default_factory=list)
    reason: str = ""


_RELATIVE_DAYS = {
    "the day before yesterday": -2, "yesterday": -1, "today": 0, "tomorrow": 1,
    "the day after tomorrow": 2, "前天": -2, "昨天": -1, "今天": 0, "明天": 1, "后天": 2,
}
_RELATIVE_MONTHS = {"last month": -1, "this month": 0, "next month": 1, "上个月": -1, "这个月": 0, "下个月": 1}
_RELATIVE_YEARS = {"last year": -1, "this year": 0, "next year": 1, "去年": -1, "今年": 0, "明年": 1}
_RELATIVE_TIME = re.compile(
    "|".join(
        re.escape(phrase) if not phrase.isascii() else rf"(?<![A-Za-z]){re.escape(phrase)}(?![A-Za-z])"
        for phrase in sorted(
            {*_RELATIVE_DAYS, *_RELATIVE_MONTHS, *_RELATIVE_YEARS}, key=lambda phrase: (-len(phrase), phrase),
        )
    ),
    re.IGNORECASE,
)


def _resolve_turn_dates(user_query: str, turn_time: str | None):
    """Ground only relative dates present in the user's original words."""
    try:
        anchor = datetime.fromisoformat(turn_time) if turn_time else None
    except ValueError:
        anchor = None
    if anchor is None or anchor.utcoffset() is None:
        return {}
    dates = {}
    for match in _RELATIVE_TIME.finditer(user_query):
        phrase = match.group().lower()
        if phrase in _RELATIVE_DAYS:
            dates[phrase] = (anchor.date() + timedelta(days=_RELATIVE_DAYS[phrase])).isoformat()
        elif phrase in _RELATIVE_MONTHS:
            year, month = divmod(anchor.year * 12 + anchor.month - 1 + _RELATIVE_MONTHS[phrase], 12)
            dates[phrase] = f"{year:04d}-{month + 1:02d}"
        else:
            dates[phrase] = f"{anchor.year + _RELATIVE_YEARS[phrase]:04d}"
    return dates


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

    def _build_messages(self, final_answer: str, user_query: str = "", *, turn_time: str | None = None,
                        resolved_dates: dict[str, str] | None = None) -> list[dict]:
        prompt = compose_memory_prompt(
            "memory_extraction",
            {
                "final_answer": final_answer, "user_query": user_query, "turn_time": turn_time or "unknown",
                "resolved_dates": ", ".join(f"{phrase} = {date}" for phrase, date in (resolved_dates or {}).items()) or "none",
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

    async def select_items(self, final_answer: str, user_query: str = "", *, turn_time: str | None = None) -> list[str]:
        dates = _resolve_turn_dates(user_query, turn_time)
        messages = self._build_messages(final_answer[: self.MAX_INPUT_CHARS], user_query=user_query,
                                        turn_time=turn_time, resolved_dates=dates)
        items = self._parse_items(await self.model_client.chat(messages))
        if not dates:
            return items
        return [_RELATIVE_TIME.sub(lambda match: dates.get(match.group().lower(), match.group()), item) for item in items]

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
