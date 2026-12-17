# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agentos.protocol import AgentMemoryReceipt, AgentMemoryStored, AgentResource, ToolBinding
from infrastructure.agentos_identity import ServicePrincipal
from management.services.memory import agentos_callback
from runtime.agentos.memory import delivery as memory_delivery
from runtime.agentos.prepared import memory as prepared_memory

ACTOR = ServicePrincipal("user-a", "tenant-a")
NOTICE = AgentMemoryStored(memory_id=17, agent_id=7, agent_version_no=1, conversation_id=42)


@pytest.fixture
def callback(monkeypatch):
    monkeypatch.setattr(agentos_callback, "can_write_automatic_memory", Mock(return_value=True))
    record = {
        "tenant_id": "tenant-a", "user_id": "user-a", "agent_id": "7", "conversation_id": "41",
        "layer": "agent", "memory_type": "short_term", "status": "active", "content": "committed",
    }
    owns = Mock(return_value=True)
    read = Mock(return_value=record)
    ingest = AsyncMock()

    async def inline(_name, fn, *args, **_options):
        return fn(*args)

    monkeypatch.setattr(agentos_callback, "run_blocking", inline)
    monkeypatch.setattr(agentos_callback, "conversation_belongs_to", owns)
    monkeypatch.setattr(agentos_callback, "get_memory_record", read)
    monkeypatch.setattr(agentos_callback, "_fanout_external_ingest", ingest)
    return SimpleNamespace(record=record, owns=owns, read=read, ingest=ingest)


@pytest.mark.asyncio
async def test_ingest_uses_committed_content_with_current_owned_conversation(callback):
    assert await agentos_callback.ingest_stored_agent_memory(NOTICE, ACTOR)
    callback.owns.assert_called_once_with(42, user_id="user-a", tenant_id="tenant-a")
    callback.read.assert_called_once_with(17, "tenant-a")
    callback.ingest.assert_awaited_once_with({**callback.record, "conversation_id": "42"}, {"memory_id": 17})


@pytest.mark.asyncio
async def test_foreign_conversation_does_not_read_record(callback):
    callback.owns.return_value = False
    assert not await agentos_callback.ingest_stored_agent_memory(NOTICE, ACTOR)
    callback.read.assert_not_called()
    callback.ingest.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("updates", [
    {"tenant_id": "tenant-b"}, {"user_id": "user-b"}, {"agent_id": "8"}, {"layer": "user"},
    {"memory_type": "long_term"}, {"status": "archived"},
])
async def test_invalid_record_does_not_ingest(callback, updates):
    callback.record.update(updates)
    assert not await agentos_callback.ingest_stored_agent_memory(NOTICE, ACTOR)
    callback.ingest.assert_not_awaited()


@pytest.mark.asyncio
async def test_external_delivery_failure_preserves_committed_tool_receipt(monkeypatch):
    store = AsyncMock(return_value=AgentMemoryReceipt(memory_id=17, event="ADD"))
    ingest = AsyncMock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(memory_delivery, "run_blocking", AsyncMock(return_value={"layer": "agent", "content": "memo"}))
    monkeypatch.setattr(memory_delivery, "ingestion_service", lambda: SimpleNamespace(send_ingest_all_enabled=ingest))
    monkeypatch.setattr(prepared_memory, "get_memory_store_service", lambda: SimpleNamespace(store=store))
    resource = AgentResource(
        agent_id=7, version_no=1, name="agent", description="", prompt_templates={},
        tools=[ToolBinding(tool_id="store_memory", version="1")],
    )
    tools, _ = prepared_memory.materialize_memory(resource, ACTOR, 42)

    result = await tools["store_memory"].metadata["memory_service"].backend_store({
        "content": "memo", "idempotency_key": "once",
    })

    assert result["event"] == "ADD" and result["memory_id"] == 17
    ingest.assert_awaited_once()
    event = ingest.await_args.kwargs
    assert (event["event_id"], event["conversation_id"], event["user_id"]) == ("17", "42", ACTOR.user_id)


@pytest.mark.asyncio
async def test_revoked_memory_policy_suppresses_external_ingest(callback, monkeypatch):
    policy = Mock(return_value=False)
    monkeypatch.setattr(agentos_callback, "can_write_automatic_memory", policy)
    assert not await agentos_callback.ingest_stored_agent_memory(NOTICE, ACTOR)
    policy.assert_called_once_with("tenant-a", "user-a", 7, 1)
    callback.ingest.assert_not_awaited()
