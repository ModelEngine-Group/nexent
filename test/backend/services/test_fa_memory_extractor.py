# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for ``management.services.memory.extraction``.

TDD tests written BEFORE the implementation exists.  Covers:

- ``_parse_items`` static parser (AC-004, AC-005, AC-006)
- ``_load_prompt`` YAML loading
- ``_build_messages`` message construction
- ``_store_items`` per-item storage with partial-failure resilience (AC-008)
- ``extract_and_store`` full pipeline (AC-003, AC-007, AC-012)
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from management.services.memory.extraction import (
    ExtractionResult,
    FaMemoryExtractor,
)
from nexent.memory.models import MemoryLayer, MemoryType


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TENANT_ID = "tenant-1"
USER_ID = "user-1"
AGENT_ID = "agent-1"
CONVERSATION_ID = "conversation-1"


def _make_extractor(
    *,
    memory_service: MagicMock | None = None,
    model_client: MagicMock | None = None,
    language: str = "en",
) -> FaMemoryExtractor:
    """Build a FaMemoryExtractor with sensible defaults for testing."""
    return FaMemoryExtractor(
        tenant_id=TENANT_ID,
        user_id=USER_ID,
        agent_id=AGENT_ID,
        conversation_id=CONVERSATION_ID,
        language=language,
        memory_service=memory_service,
        model_client=model_client,
    )


def _mock_memory_service() -> MagicMock:
    """Return a MagicMock pre-configured as an async MemoryService."""
    service = MagicMock()
    service.store_memory = AsyncMock(
        return_value=MagicMock(memory_id="mem-1", event="ADD"),
    )
    return service


def _mock_model_client(response_text: str) -> MagicMock:
    """Return a MagicMock whose async ``chat`` method returns *response_text*."""
    client = MagicMock()
    client.chat = AsyncMock(return_value=response_text)
    return client


# ===================================================================
# Parser tests  (AC-004, AC-005, AC-006)
# ===================================================================



# ===================================================================
# Prompt loading tests
# ===================================================================


class TestPromptLoading:
    """Tests for ``_load_prompt`` and ``_build_messages``."""

    def test_load_prompt_system_contains_extraction_rules(self):
        extractor = _make_extractor()
        prompt = extractor._load_prompt()
        assert "memory" in prompt["system"].lower()

# ===================================================================
# Store items tests  (AC-008)
# ===================================================================


class TestStoreItems:
    """Tests for ``_store_items`` async storage with per-item error handling."""

    @pytest.mark.asyncio
    async def test_store_items_partial_failure(self, caplog):
        caplog.set_level(logging.WARNING)
        service = _mock_memory_service()
        service.store_memory.side_effect = [
            MagicMock(memory_id="mem-1", event="ADD"),
            RuntimeError("backend unavailable"),
            MagicMock(memory_id="mem-3", event="ADD"),
        ]
        extractor = _make_extractor(memory_service=service)

        results = await extractor._store_items(["Item A", "Item B", "Item C"])

        assert len(results) == 2
        assert results[0]["content"] == "Item A"
        assert results[1]["content"] == "Item C"
        assert service.store_memory.call_count == 3

# ===================================================================
# Full pipeline tests  (AC-003, AC-007, AC-012)
# ===================================================================


class TestExtractAndStore:
    """Tests for ``extract_and_store`` end-to-end pipeline."""

    @pytest.mark.asyncio
    async def test_extract_and_store_whitespace_only_answer(self):
        extractor = _make_extractor(
            memory_service=_mock_memory_service(),
            model_client=_mock_model_client("should not be called"),
        )

        result = await extractor.extract_and_store("   \n\t  ")

        assert result.reason == "empty_final_answer"
        assert result.items == []

    @pytest.mark.asyncio
    async def test_extract_and_store_no_llm_configured(self):
        extractor = _make_extractor(
            memory_service=_mock_memory_service(),
            model_client=None,
        )

        result = await extractor.extract_and_store("Some valid answer.")

        assert result.reason == "no_llm_configured"
        assert result.items == []

    @pytest.mark.asyncio
    async def test_extract_and_store_llm_timeout(self, caplog):
        caplog.set_level(logging.ERROR)
        client = MagicMock()
        client.chat = AsyncMock(side_effect=TimeoutError("LLM timed out"))
        extractor = _make_extractor(
            memory_service=_mock_memory_service(),
            model_client=client,
        )

        result = await extractor.extract_and_store("Some answer text.")

        assert result.reason == "llm_error"
        assert result.items == []

    @pytest.mark.asyncio
    async def test_extract_and_store_truncation(self):
        long_answer = "A" * (FaMemoryExtractor.MAX_INPUT_CHARS + 5000)
        captured_args = {}

        async def capture_chat(messages, **kwargs):
            captured_args["messages"] = messages
            return "<no-memory/>"

        client = MagicMock()
        client.chat = AsyncMock(side_effect=capture_chat)
        extractor = _make_extractor(
            memory_service=_mock_memory_service(),
            model_client=client,
        )

        result = await extractor.extract_and_store(long_answer)

        user_msg = captured_args["messages"][1]["content"]
        assert len(user_msg) < len(long_answer)
        assert result.reason == "no_items"

    @pytest.mark.asyncio
    async def test_extract_and_store_uses_agent_layer_and_short_term(self):
        """Verify layer=AGENT and memory_type=SHORT_TERM on store calls."""
        llm_response = "<memory-item>Preference noted</memory-item>"
        model_client = _mock_model_client(llm_response)
        service = _mock_memory_service()
        service.store_memory.return_value = MagicMock(
            memory_id="mem-1", event="ADD"
        )
        extractor = _make_extractor(
            memory_service=service,
            model_client=model_client,
        )

        await extractor.extract_and_store("Some answer.")

        call_kwargs = service.store_memory.call_args.kwargs
        assert call_kwargs["layer"] == MemoryLayer.AGENT
        assert call_kwargs["memory_type"] == MemoryType.SHORT_TERM


# ===================================================================
# ExtractionResult dataclass tests
# ===================================================================


class TestExtractionResult:
    """Tests for the ExtractionResult dataclass."""

    def test_extraction_result_fields(self):
        result = ExtractionResult(
            items=[{"content": "test", "memory_id": "m1", "event": "ADD"}],
            reason="ok",
        )
        assert result.items == [
            {"content": "test", "memory_id": "m1", "event": "ADD"}
        ]
        assert result.reason == "ok"

    def test_extraction_result_empty(self):
        result = ExtractionResult(items=[], reason="no_items")
        assert result.items == []
        assert result.reason == "no_items"


@pytest.mark.asyncio
async def test_agentos_extraction_model_preserves_scope_and_sampling(monkeypatch):
    from management.services.memory import extraction

    invoke = AsyncMock(return_value="<memory-item>fact</memory-item>")
    monkeypatch.setattr(extraction, "invoke_chat_messages", invoke)
    model = extraction.AgentOSMemoryExtractionModel(model_id=42, user_id="owner", tenant_id="tenant")
    assert await model.chat([{"role": "user", "content": "question"}]) == "<memory-item>fact</memory-item>"
    kwargs = invoke.await_args.kwargs
    assert (kwargs["model_id"], kwargs["user_id"], kwargs["tenant_id"]) == (42, "owner", "tenant")
    assert [message.model_dump() for message in kwargs["messages"]] == [{"role": "user", "content": "question"}]
    assert (kwargs["options"].temperature, kwargs["options"].top_p) == (0.1, 0.9)
