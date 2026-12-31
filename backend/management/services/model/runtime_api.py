# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Submit chat, embedding and rerank requests to Runtime through the signed AgentOS API."""

import asyncio
import math
from contextlib import contextmanager
from contextvars import ContextVar

from agentos.protocol import (
    ChatInvocation,
    ChatMessage,
    ChatOptions,
    EmbeddingInvocation,
    RerankInvocation,
)
from contracts.constants import environment
from contracts.model.selection import model_record_revision
from agentos.errors import RuntimeServiceUnavailableError
from web.agentos_client import AgentOSClient
from nexent.core.models.response_text import remove_think_blocks
from nexent.core.concurrency.cancellation import RunTerminated

from web.client import create_httpx_client

_worker_cancellation = ContextVar('management_model_worker_cancellation', default=None)


@contextmanager
def worker_model_cancellation(scope):
    """Bind synchronous model calls to their owning managed worker's cancellation."""
    token = _worker_cancellation.set(scope)
    try:
        if scope.cancelled:
            raise RunTerminated()
        yield
    finally:
        _worker_cancellation.reset(token)


def _model_client():
    return AgentOSClient(environment.RUNTIME_SERVICE_URL, create_httpx_client)


async def invoke_chat_prompt(
    *,
    model_id: int,
    system_prompt: str,
    user_prompt: str,
    user_id: str,
    tenant_id: str,
    options: ChatOptions | None = None,
) -> str:
    return await invoke_chat_messages(
        model_id=model_id,
        messages=[
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content=user_prompt),
        ],
        user_id=user_id,
        tenant_id=tenant_id,
        options=options,
    )


async def invoke_chat_messages(
    *,
    model_id: int,
    messages: list[ChatMessage],
    user_id: str,
    tenant_id: str,
    options: ChatOptions | None = None,
) -> str:
    payload = ChatInvocation(model_id=model_id, input=messages, options=options)
    result = await _model_client().invoke_model(payload, user_id, tenant_id)
    content = result.output.get("content") if isinstance(result.output, dict) else None
    return content if isinstance(content, str) else ""


def invoke_chat_prompt_in_worker(
    *, model_id: int, system_prompt: str, user_prompt: str, user_id: str, tenant_id: str,
) -> str:
    """Invoke AgentOS from an existing synchronous job worker."""
    async def execute():
        scope = _worker_cancellation.get()
        token = None
        if scope is not None:
            if scope.cancelled:
                raise RunTerminated()
            loop, task = asyncio.get_running_loop(), asyncio.current_task()
            token = scope.register_closer(lambda: loop.call_soon_threadsafe(task.cancel))
        try:
            return await invoke_chat_prompt(
                model_id=model_id, system_prompt=system_prompt, user_prompt=user_prompt,
                user_id=user_id, tenant_id=tenant_id, options=ChatOptions(temperature=0.3, top_p=0.95),
            )
        except asyncio.CancelledError:
            if scope is not None and scope.cancelled:
                raise RunTerminated() from None
            raise
        finally:
            if token is not None:
                scope.unregister_closer(token)
    output = asyncio.run(execute())
    return remove_think_blocks(output).strip()


async def embed_query(
    *, model_id: int, query: str, user_id: str, tenant_id: str, revision: str | None = None, client=None,
) -> list[float]:
    """Obtain one query vector using the tenant's Runtime model binding."""
    payload = EmbeddingInvocation(model_id=model_id, input=[query], expected_revision=revision)
    output = (await (client or _model_client()).invoke_model(payload, user_id, tenant_id)).output
    if not isinstance(output, list) or len(output) != 1 or not isinstance(output[0], list):
        raise RuntimeServiceUnavailableError("Invalid AgentOS query embedding response")
    vector = output[0]
    if not vector or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
        raise RuntimeServiceUnavailableError("Invalid AgentOS query embedding vector")
    return vector


def embed_query_in_worker(*, model_id: int, query: str, user_id: str, tenant_id: str) -> list[float]:
    """Obtain one query vector from an existing synchronous evaluation worker."""
    return asyncio.run(embed_query(model_id=model_id, query=query, user_id=user_id, tenant_id=tenant_id))


class ToolReranker:
    """Synchronous search-tool interface used in the validation worker."""

    def __init__(self, record, user_id, tenant_id):
        self.model_id = record["model_id"]
        self.revision = model_record_revision(record)
        self.user_id = user_id
        self.tenant_id = tenant_id

    def rerank(self, query, documents, top_n=None):
        payload = RerankInvocation(
            model_id=self.model_id, expected_revision=self.revision,
            input={"query": query, "documents": documents}, options={"top_n": top_n},
        )
        return asyncio.run(_model_client().invoke_model(payload, self.user_id, self.tenant_id)).output


def resolve_tool_reranker(tenant_id, user_id, model_name):
    from infrastructure.rdb.model_bindings import find_named_rerank_record, get_bound_model

    if not tenant_id or not user_id:
        raise ValueError("Tenant and user are required for reranking")
    record = find_named_rerank_record(tenant_id, model_name) or get_bound_model(tenant_id, "rerank")
    if not record or record.get("model_type") != "rerank":
        return None
    return ToolReranker(record, user_id, tenant_id)


class ResourceEmbeddings:
    """Run one NL2Agent embedding batch from the synchronous index worker."""

    def __init__(self, scope, record: dict):
        self.user_id = scope.user_id
        self.tenant_id = scope.tenant_id
        self.model_id = record["model_id"]
        self.revision = model_record_revision(record)

    def get_embeddings(self, inputs, *, timeout, retries):
        if retries:
            raise ValueError("Resource embedding batches do not retry")

        async def invoke():
            payload = EmbeddingInvocation(
                model_id=self.model_id, input=inputs, expected_revision=self.revision,
            )
            async with asyncio.timeout(timeout):
                result = await _model_client().invoke_model(payload, self.user_id, self.tenant_id)
            return result.output

        return asyncio.run(invoke())
