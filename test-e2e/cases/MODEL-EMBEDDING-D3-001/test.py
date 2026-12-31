# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Observe actual TCP connection lifetime across Runtime embedding adapters."""

import asyncio
import json
from time import monotonic

import pytest

from runtime.agentos.memory import embedding_health as memory_embedding_health
from nexent.core.gateway.modality.embedding.openai import OpenAICompatibleEmbeddingAdapter
from nexent.core.gateway.model_context import EmbeddingContext
from nexent.memory.embedding_model import EmbeddingModelInfo
from runtime.model.embedding_http import embedding_http_lifespan
from runtime.model.memory_embedding import compute_runtime_embedding


@pytest.mark.case_id("MODEL-EMBEDDING-D3-001")
@pytest.mark.stage("D3")
@pytest.mark.asyncio
async def test_runtime_embedding_connections(monkeypatch):
    monkeypatch.setattr(memory_embedding_health, "MEMORY_EMBEDDING_COOLDOWN_SECONDS", 0)
    connections, requests, finished = [], [], []

    async def peer(reader, writer):
        connections.append(writer)
        finished.append(asyncio.current_task())
        try:
            while line := await reader.readline():
                headers = {}
                while (row := await reader.readline()) not in (b"", b"\r\n"):
                    key, value = row.decode().split(":", 1)
                    headers[key.lower()] = value.strip()
                body = json.loads(await reader.readexactly(int(headers["content-length"])))
                requests.append((writer, line, headers, body))
                payload = b'{"data":[{"embedding":[0.25,0.75]}]}'
                writer.write(b"HTTP/1.1 200 OK\r\nSet-Cookie: session=private; Path=/\r\n"
                             + f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(peer, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/embeddings"
    model = EmbeddingModelInfo("test", 2, url, "", model_id=1)
    try:
        async with server, embedding_http_lifespan():
            for index, tenant in enumerate(["a", "a", "b"]):
                adapter = OpenAICompatibleEmbeddingAdapter(EmbeddingContext(
                    model_name="test", api_key=f"dummy-{index}", tenant_id=tenant, base_url=url,
                    modality="embedding", factory="openai",
                ))
                vector = await compute_runtime_embedding(
                    f"query-{index}", model, tenant_id=tenant, deadline=monotonic() + 3, client=adapter,
                )
                assert vector == [0.25, 0.75]
                assert len(requests) == index + 1
                _, line, headers, body = requests[index]
                assert line == b"POST /embeddings HTTP/1.1\r\n"
                assert headers["authorization"] == f"Bearer dummy-{index}"
                assert "cookie" not in headers
                assert body == {"model": "test", "input": [f"query-{index}"]}
            assert requests[0][0] is requests[1][0]
            assert requests[2][0] is not requests[0][0]
            assert len(connections) == 2 and all(not w.is_closing() for w in connections)
        await asyncio.wait_for(asyncio.gather(*finished), 2)
        assert all(w.is_closing() for w in connections)
    finally:
        for writer in connections:
            writer.close()
        await asyncio.gather(*finished, return_exceptions=True)
