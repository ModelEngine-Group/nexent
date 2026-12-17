# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ``sdk.nexent.memory.service`` (MemoryService facade).

These tests focus on memory_service.store_memory / search_memory and the
helper classmethods. They run without any database or network access; the
embedding model and backend hooks are replaced with lightweight fakes so we
can exercise the policy-enforcement branches and payload translation paths.
"""

import hashlib

import pytest

from nexent.memory.embedding_model import EmbeddingModelInfo
from nexent.memory.models import (
    MemoryLayer,
    MemorySearchRequest,
    MemorySearchResult,
    MemoryType,
)
from nexent.memory.service import (
    MemoryService,
    get_memory_service,
    reset_memory_service,
)


# ---------------------------------------------------------------------------
# Helpers / fakes
# ---------------------------------------------------------------------------


class _FakeEmbedding:
    """Minimal fake of OpenAICompatibleEmbedding used by MemoryService."""

    def __init__(self, vector=None, error=None):
        self._vector = vector if vector is not None else [0.1, 0.2, 0.3]
        self._error = error
        self.calls = []

    def get_embeddings(self, text):
        self.calls.append(text)
        if self._error is not None:
            raise self._error
        return [self._vector]


def _embedding_model_info(name="text-embedding-3-small", dim=3, repo="openai"):
    return EmbeddingModelInfo(
        model_name=name,
        dimension=dim,
        base_url="http://example.com",
        api_key="x",
        model_repo=repo,
    )


# ---------------------------------------------------------------------------
# store_memory: policy / permission
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_store_memory_rejects_long_term_for_agent():
    """Even at the agent layer, long-term writes are forbidden for agents."""
    service = MemoryService()

    with pytest.raises(PermissionError):
        await service.store_memory(
            content="x",
            tenant_id="t",
            user_id="u",
            agent_id="a",
            layer=MemoryLayer.AGENT,
            memory_type=MemoryType.LONG_TERM,
        )


# ---------------------------------------------------------------------------
# store_memory: default behavior (no embedding model, no backend hook)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_store_memory_uses_generated_uuid_without_backend():
    """Without a backend hook, the SDK still produces a stable result."""
    service = MemoryService()

    result = await service.store_memory(
        content="hello",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layer=MemoryLayer.AGENT,
        memory_type=MemoryType.SHORT_TERM,
    )

    assert result.event == "ADD"
    assert result.content == "hello"
    assert result.layer == MemoryLayer.AGENT
    assert result.memory_type == MemoryType.SHORT_TERM
    # memory_id is uuid-generated when no backend overrides it
    assert result.memory_id


@pytest.mark.asyncio
async def test_store_memory_uses_caller_provided_idempotency_key():
    captured = {}

    async def backend_store(payload):
        captured.update(payload)
        return {}

    service = MemoryService(backend_store=backend_store)
    await service.store_memory(
        content="hi",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layer=MemoryLayer.AGENT,
        memory_type=MemoryType.SHORT_TERM,
        idempotency_key="custom-key",
    )

    assert captured["idempotency_key"] == "custom-key"


@pytest.mark.asyncio
async def test_store_memory_invokes_embedding_model_when_missing(caplog):
    captured = {}

    async def backend_store(payload):
        captured.update(payload)
        return {}

    fake_emb = _FakeEmbedding(vector=[0.5, 0.6, 0.7])
    service = MemoryService(
        embedding_model=fake_emb, backend_store=backend_store,
    )

    await service.store_memory(
        content="hello world",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layer=MemoryLayer.AGENT,
        memory_type=MemoryType.SHORT_TERM,
    )

    assert captured["embedding"] == [0.5, 0.6, 0.7]
    assert fake_emb.calls == ["hello world"]


@pytest.mark.asyncio
async def test_store_memory_tolerates_embedding_failure(caplog):
    """If embedding generation fails, store_memory proceeds without it."""
    captured = {}

    async def backend_store(payload):
        captured.update(payload)
        return {}

    fake_emb = _FakeEmbedding(error=RuntimeError("down"))
    service = MemoryService(
        embedding_model=fake_emb, backend_store=backend_store,
    )

    result = await service.store_memory(
        content="hello",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layer=MemoryLayer.AGENT,
        memory_type=MemoryType.SHORT_TERM,
    )

    assert result.event == "ADD"
    assert captured["embedding"] is None


@pytest.mark.asyncio
async def test_store_memory_propagates_backend_hook_exception():
    """backend_store errors should bubble up after being logged."""

    async def backend_store(payload):
        raise RuntimeError("boom")

    service = MemoryService(backend_store=backend_store)
    with pytest.raises(RuntimeError, match="boom"):
        await service.store_memory(
            content="x",
            tenant_id="t",
            user_id="u",
            agent_id="a",
            layer=MemoryLayer.AGENT,
            memory_type=MemoryType.SHORT_TERM,
        )


# ---------------------------------------------------------------------------
# search_memory: layer handling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_memory_returns_empty_when_agent_layer_not_requested():
    """Only the agent layer uses vector retrieval; full-context layers return []."""
    service = MemoryService()
    results = await service.search_memory(
        query="anything",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layers=[MemoryLayer.USER, MemoryLayer.TENANT],
    )
    assert results == []


@pytest.mark.asyncio
async def test_search_memory_returns_empty_when_no_embedding_model():
    """Without an embedding model and no provided embedding, no search runs."""

    async def backend_search(_payload):
        raise AssertionError("backend_search should not be called")

    service = MemoryService(backend_search=backend_search)
    results = await service.search_memory(
        query="hi",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layers=[MemoryLayer.AGENT],
    )
    assert results == []


@pytest.mark.asyncio
async def test_search_memory_returns_empty_when_embedding_generation_fails(caplog):
    """Embedding failures are tolerated by returning an empty list."""

    async def backend_search(_payload):
        raise AssertionError("backend_search should not be called")

    fake_emb = _FakeEmbedding(error=RuntimeError("down"))
    service = MemoryService(
        embedding_model=fake_emb, backend_search=backend_search,
    )

    results = await service.search_memory(
        query="hi",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layers=[MemoryLayer.AGENT],
    )
    assert results == []


@pytest.mark.asyncio
async def test_search_memory_no_backend_search_returns_empty():
    """Without backend_search hook, results are [] even with embedding."""
    service = MemoryService(
        embedding_model=_FakeEmbedding(),
        embedding_model_info=_embedding_model_info(),
    )
    results = await service.search_memory(
        query="hi",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layers=[MemoryLayer.AGENT],
    )
    assert results == []


@pytest.mark.asyncio
async def test_search_memory_backend_exception_returns_empty(caplog):
    """A backend_search exception is logged and turned into an empty list."""

    async def backend_search(_payload):
        raise RuntimeError("backend down")

    service = MemoryService(
        embedding_model=_FakeEmbedding(),
        backend_search=backend_search,
        embedding_model_info=_embedding_model_info(),
    )
    results = await service.search_memory(
        query="hi",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layers=[MemoryLayer.AGENT],
    )
    assert results == []


@pytest.mark.asyncio
async def test_search_memory_normalizes_hits():
    """Result normalization handles missing fields and an invalid layer value."""

    async def backend_search(_payload):
        return [
            # missing layer → falls back to AGENT; id field used as memory_id
            {"id": 11, "content": "c1", "score": 0.9},
            # invalid layer → falls back to AGENT
            {"memory_id": 22, "content": "c2", "score": 0.7, "layer": "bogus"},
            # external flag preserved
            {
                "memory_id": 33,
                "content": "c3",
                "score": 0.5,
                "layer": "agent",
                "is_external": True,
                "source": "mem0",
            },
            # missing score defaults to 0.0
            {"memory_id": 44, "content": "c4", "layer": "agent"},
        ]

    service = MemoryService(
        embedding_model=_FakeEmbedding(),
        backend_search=backend_search,
        embedding_model_info=_embedding_model_info(),
    )

    results = await service.search_memory(
        query="x",
        tenant_id="t",
        user_id="u",
        agent_id="a",
        layers=[MemoryLayer.AGENT],
    )

    assert len(results) == 4
    assert results[0].memory_id == 11
    assert results[0].layer == MemoryLayer.AGENT  # defaulted
    assert results[1].memory_id == 22
    assert results[1].layer == MemoryLayer.AGENT  # invalid layer fell back to AGENT
    assert results[2].is_external is True
    assert results[2].source == "mem0"
    assert results[2].metadata.get("tenant_id") == "t"
    assert results[3].score == 0.0


@pytest.mark.asyncio
async def test_search_memory_default_layers_when_none_provided():
    """If layers is None, the policy default is used."""
    captured = {}

    async def backend_search(payload):
        captured.update(payload)
        return []

    service = MemoryService(
        embedding_model=_FakeEmbedding(),
        backend_search=backend_search,
        embedding_model_info=_embedding_model_info(),
    )
    await service.search_memory(
        query="x",
        tenant_id="t",
        user_id="u",
        agent_id="a",
    )

    assert MemoryLayer.AGENT in captured["layers"]


# ---------------------------------------------------------------------------
# Helpers / static helpers
# ---------------------------------------------------------------------------


def test_get_index_name_returns_none_without_info():
    service = MemoryService()
    assert service._get_index_name() is None


# ---------------------------------------------------------------------------
# Module-level service accessors
# ---------------------------------------------------------------------------


def test_get_memory_service_returns_singleton_instance():
    reset_memory_service()
    a = get_memory_service()
    b = get_memory_service()
    assert isinstance(a, MemoryService)
    assert a is b


# ---------------------------------------------------------------------------
# EmbeddingModelInfo passed into _get_index_name
# ---------------------------------------------------------------------------


def test_get_index_name_handles_missing_model_repo():
    info = EmbeddingModelInfo(
        model_name="text-emb",
        dimension=64,
        base_url="http://x",
        api_key="k",
    )
    service = MemoryService(embedding_model_info=info)
    assert service._get_index_name() == "mem_text-emb_64"
