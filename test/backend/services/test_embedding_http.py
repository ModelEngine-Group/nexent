# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime-only HTTP client ownership for automatic memory embeddings."""

import asyncio
from time import monotonic

import httpx
import pytest

from nexent.core.gateway.modality.embedding.openai import OpenAICompatibleEmbeddingAdapter
from nexent.core.gateway.model_context import EmbeddingContext
from nexent.memory.embedding_model import EmbeddingModelInfo
from runtime.model import embedding_http, memory_embedding


@pytest.mark.asyncio
async def test_clients_are_scoped_and_eviction_never_closes_a_lease(monkeypatch):
    monkeypatch.setattr(embedding_http, "_MAX_IDLE_CLIENTS", 1)
    async with embedding_http.embedding_http_lifespan() as pool:
        assert embedding_http.current_embedding_pool() is pool
        async with pool.acquire("a", "https://example.org/v1", True) as first:
            async with pool.acquire("a", "https://example.org/v2", True) as shared:
                assert shared is first
            async with pool.acquire("a", "https://example.org/v1", False) as insecure:
                assert insecure is not first
            async with pool.acquire("a", "https://example.org:9000/v1", True) as other:
                assert other is not first
            assert insecure.is_closed and not other.is_closed
            assert not first.is_closed
        assert other.is_closed and not first.is_closed
    assert first.is_closed
    assert embedding_http.current_embedding_pool() is None


@pytest.mark.asyncio
async def test_duplicate_lifespan_preserves_the_active_pool():
    async with embedding_http.embedding_http_lifespan() as owner:
        with pytest.raises(RuntimeError, match="already started"):
            async with embedding_http.embedding_http_lifespan():
                pytest.fail("A second lifespan must not replace the active pool")
        assert embedding_http.current_embedding_pool() is owner
    assert embedding_http.current_embedding_pool() is None


@pytest.mark.asyncio
async def test_lifespan_releases_clients_on_failure_and_allows_restart():
    with pytest.raises(RuntimeError, match="startup failed"):
        async with embedding_http.embedding_http_lifespan() as pool:
            async with pool.acquire("tenant", "https://model.test", True) as client:
                raise RuntimeError("startup failed")
    assert client.is_closed and embedding_http.current_embedding_pool() is None
    async with embedding_http.embedding_http_lifespan() as restarted:
        assert restarted is not pool


@pytest.mark.asyncio
async def test_deadlines_and_pool_contention_are_local_to_each_call(mocker):
    health = mocker.patch.object(memory_embedding, "run_embedding_health", return_value="")
    post = mocker.patch.object(httpx.AsyncClient, "post", autospec=True)
    post.side_effect = [
        httpx.PoolTimeout("local contention"),
        httpx.Response(200, request=httpx.Request("POST", "https://model.test"),
                       json={"data": [{"embedding": [0.25, 0.75]}]}),
    ]
    adapter = OpenAICompatibleEmbeddingAdapter(EmbeddingContext(
        model_name="embed", api_key="dummy", tenant_id="tenant", base_url="https://model.test",
        modality="embedding", factory="openai",
    ))
    model = EmbeddingModelInfo("embed", 2, "https://model.test", "", model_id=1)
    async with embedding_http.embedding_http_lifespan():
        async def embed(seconds):
            return await memory_embedding.compute_runtime_embedding(
                "sample", model, tenant_id="tenant", deadline=monotonic() + seconds, client=adapter,
            )

        assert await embed(3) is None
        assert await embed(0.9) == [0.25, 0.75]
        assert post.await_count == 2
        first, second = post.await_args_list
        assert first.args[0] is second.args[0]
        assert first.kwargs["timeout"].pool == 1
        assert 1 < first.kwargs["timeout"].read < 3
        assert 0 < second.kwargs["timeout"].pool == second.kwargs["timeout"].read < 0.9
        assert [item.args[0] for item in health.await_args_list] == [memory_embedding.admit_embedding] * 2


@pytest.mark.asyncio
async def test_cancellation_releases_only_the_cancelled_borrower():
    entered = asyncio.Event()
    async with embedding_http.embedding_http_lifespan() as pool:
        async with pool.acquire("tenant", "https://model.test", True) as client:
            async def cancelled_request():
                async with pool.acquire("tenant", "https://model.test", True) as shared:
                    assert shared is client
                    entered.set()
                    await asyncio.Future()

            task = asyncio.create_task(cancelled_request())
            await asyncio.wait_for(entered.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not client.is_closed
        async with pool.acquire("tenant", "https://model.test", True) as next_client:
            assert next_client is client
    assert client.is_closed
