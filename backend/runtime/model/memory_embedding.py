# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deadline-aware embedding for automatic memory operations."""

import asyncio
import logging
import math
from functools import partial

import httpx
import requests

from infrastructure.memory_embedding_health import (
    admit_embedding, embedding_circuit_key, record_embedding_failure, record_embedding_success, run_embedding_health,
)
from infrastructure.memory_io import remaining_time
from nexent.core.gateway.modality.embedding.embedding_adapter import EmbeddingRequest
from nexent.core.gateway.modality.embedding.openai import InvalidEmbeddingResponse, OpenAICompatibleEmbeddingAdapter
from nexent.memory.embedding_model import EmbeddingModelInfo
from runtime.model.embedding_http import current_embedding_pool

logger = logging.getLogger(__name__)


async def compute_runtime_embedding(
    content: str, model_info: EmbeddingModelInfo, *, tenant_id: str, deadline: float, client,
) -> list[float] | None:
    """Make one bounded attempt and open the circuit only for upstream failures."""
    if remaining_time(deadline) <= 0:
        return None
    key = embedding_circuit_key(tenant_id, model_info)
    token = await run_embedding_health(admit_embedding, key, deadline=deadline)
    if token is None:
        logger.info("event=memory_embedding_skipped reason=circuit_open tenant_id=%s", tenant_id)
        return None
    timeout = remaining_time(deadline) - 0.05
    if timeout <= 0:
        return None
    budget = asyncio.timeout(timeout)
    try:
        async with budget:
            if callable(getattr(client, "get_embeddings_with_deadline", None)):
                options = {}
                pool = current_embedding_pool()
                if pool is not None and isinstance(client, OpenAICompatibleEmbeddingAdapter):
                    options["client_provider"] = partial(pool.acquire, tenant_id)
                vectors = await client.get_embeddings_with_deadline(content, timeout=timeout, **options)
            else:
                vectors = await client.invoke(EmbeddingRequest(
                    [content], timeout=timeout, retries=0, worker_lane="model-embedding",
                ))
        vector = vectors[0] if isinstance(vectors, list) and len(vectors) == 1 else None
        if not isinstance(vector, list) or len(vector) != model_info.dimension or not vector:
            raise InvalidEmbeddingResponse("Unexpected embedding dimension")
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
            raise InvalidEmbeddingResponse("Embedding vector contains invalid values")
    except Exception as exc:
        status = (exc.response.status_code if isinstance(exc, (httpx.HTTPStatusError, requests.HTTPError))
                  and exc.response is not None else 0)
        # A transport timeout at the caller-selected deadline is also budget
        # exhaustion, not independent evidence that the shared model is down.
        budget_exhausted = budget.expired() or (
            isinstance(exc, (TimeoutError, httpx.TimeoutException, requests.Timeout))
            and remaining_time(deadline) <= 0.05
        )
        # Local pool contention does not indicate an unhealthy embedding service.
        if not budget_exhausted and not isinstance(exc, httpx.PoolTimeout) and (
            isinstance(exc, (TimeoutError, httpx.TransportError, requests.Timeout, requests.ConnectionError, InvalidEmbeddingResponse))
            or status in (408, 429)
            or status >= 500
        ):
            await run_embedding_health(record_embedding_failure, key, deadline=deadline)
        logger.warning("event=memory_embedding_failed tenant_id=%s error_type=%s status=%s",
                       tenant_id, type(exc).__name__, status or None)
        return None
    if token:
        await run_embedding_health(record_embedding_success, key, token, deadline=deadline)
    return [float(value) for value in vector] if remaining_time(deadline) > 0 else None
