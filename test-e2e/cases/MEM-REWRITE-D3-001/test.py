# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify deleted Memory write suppression with real PostgreSQL and Elasticsearch."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from shared.postgres import apply_product_postgres_env

apply_product_postgres_env()

from contracts.agentos import AgentMemoryStore, AgentResource, ToolBinding
from contracts.constants.environment import ES_API_KEY, ES_HOST
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.client import db_client
from infrastructure.rdb.memory_record import MemoryRecord
from infrastructure.rdb import memory_store
from infrastructure.vdb.memory_index import MemoryIndexService
from management.services.memory.records import MemoryRecordService
from nexent.core.concurrency import LanePolicy, ThreadManager, clear_default_thread_manager, set_default_thread_manager
from nexent.memory.embedding_model import EmbeddingModelInfo
from nexent.vector_database.elasticsearch_core import ElasticSearchCore
from runtime.agentos import memory, prepared_memory


@pytest.fixture
def memory_storage(monkeypatch):
    if not ES_HOST:
        pytest.skip("ELASTICSEARCH_HOST must address the test Elasticsearch service")
    suffix = uuid4().hex
    schema = "memory_rewrite_" + suffix
    base_engine = db_client.engine
    scoped_engine = base_engine.execution_options(schema_translate_map={"nexent": schema})
    model = EmbeddingModelInfo(model_name=schema, dimension=3, base_url="", api_key="", model_id=1)
    vector_core = ElasticSearchCore(ES_HOST, ES_API_KEY)
    index = MemoryIndexService(vector_core)
    index_name = model.get_index_name()
    factory = sessionmaker(bind=scoped_engine)
    threads = ThreadManager("memory-rewrite-case", {"memory-write": LanePolicy("memory-write", 2, 2)})
    threads.start()
    set_default_thread_manager(threads)
    try:
        with scoped_engine.begin() as connection:
            connection.execute(CreateSchema(schema))
            MemoryRecord.__table__.create(connection)
        monkeypatch.setattr(db_client, "session_maker", factory)
        monkeypatch.setattr(memory_store, "_require_scope", lambda *_: None)
        monkeypatch.setattr(memory_store, "_require_automatic_memory", lambda *_: None)
        monkeypatch.setattr(memory, "_load_embedding", lambda _: model)
        yield SimpleNamespace(factory=factory, index=index, index_name=index_name, vector_core=vector_core)
    finally:
        clear_default_thread_manager(threads)
        try:
            drained = asyncio.run(threads.shutdown(timeout=5))
            assert not drained.stuck_execution_ids
        finally:
            try:
                if vector_core.client.indices.exists(index=index_name):
                    assert index.drop_index(index_name)
                assert not vector_core.client.indices.exists(index=index_name)
            finally:
                vector_core.client.close()
                with scoped_engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True, if_exists=True))
                with base_engine.connect() as connection:
                    assert connection.scalar(text("SELECT to_regnamespace(:schema)"), {"schema": schema}) is None


@pytest.mark.asyncio
async def test_deleted_record_suppression(memory_storage, monkeypatch):
    fixture = memory_storage
    actor = ServicePrincipal("owner", "tenant")
    other = ServicePrincipal("other-owner", "tenant")
    original = "My preferred workspace has natural light"
    paraphrase = "I like working in a sunlit room"
    unrelated = "I prefer tea in the afternoon"
    model_service = AsyncMock()
    model_service.invoke.return_value = SimpleNamespace(output=[[1.0, 0.1, 0.0]])
    store = memory.AgentMemoryStoreService(model_service, fixture.index)

    async def store_text(content, key, vector, principal=actor):
        return await store.store(
            AgentMemoryStore(agent_id=7, conversation_id=42, content=content, idempotency_key=key, embedding=vector),
            principal,
        )

    def recall():
        return fixture.index.search_similar(
            index_name=fixture.index_name, embedding=[1.0, 0.0, 0.0],
            tenant_id=actor.tenant_id, user_id=actor.user_id, agent_id="7",
        )

    created = await store_text(original, "first", [1.0, 0.0, 0.0])
    assert created.memory_id and created.indexed
    fixture.vector_core.client.indices.refresh(index=fixture.index_name)
    assert [hit["memory_id"] for hit in recall()] == [str(created.memory_id)]

    management = MemoryRecordService(index_service=fixture.index)
    assert management.soft_delete_memory(created.memory_id, actor.tenant_id, updated_by=actor.user_id)
    assert recall() == []
    deleted = fixture.vector_core.client.get(index=fixture.index_name, id=str(created.memory_id))["_source"]
    assert deleted["embedding"] == [1.0, 0.0, 0.0]
    assert deleted["content"] == "" and deleted["metadata"]["deleted"] is True

    suppressed = await store_text(paraphrase, "rewrite", [1.0, 0.1, 0.0])
    assert suppressed.event == "SUPPRESSED" and suppressed.memory_id is None
    assert (await store_text(unrelated, "unrelated", [0.0, 1.0, 0.0])).event == "ADD"
    assert (await store_text(paraphrase, "different-owner", [1.0, 0.1, 0.0], other)).event == "ADD"

    notify = AsyncMock()
    monkeypatch.setattr(prepared_memory, "get_memory_store_service", lambda: store)
    monkeypatch.setattr(prepared_memory, "notify_memory_stored", notify)
    resource = AgentResource(
        agent_id=7, version_no=1, name="memory-agent", description="", prompt_templates={},
        tools=[ToolBinding(tool_id="store_memory", version="1")],
    )
    request = {"content": paraphrase, "idempotency_key": "tool-rewrite", "force": True}

    async def call_tool(query):
        tools, _ = prepared_memory.materialize_memory(resource, actor, 43, user_query=query)
        return await tools["store_memory"].metadata["memory_service"].backend_store(request)

    assert (await call_tool("Where should I work today?"))["event"] == "SUPPRESSED"
    notify.assert_not_awaited()
    forced = await call_tool(f"Please remember: {paraphrase}")
    assert forced["event"] == "ADD" and forced["memory_id"] != created.memory_id
    notify.assert_awaited_once()

    historical = "An older fact whose vector was removed before this release"
    with fixture.factory.begin() as session:
        session.add(MemoryRecord(
            tenant_id=actor.tenant_id, user_id=actor.user_id, agent_id="7",
            layer="agent", memory_type="short_term", status="archived", delete_flag="Y",
            content=historical, idempotency_key="historical", es_index_name=fixture.index_name,
        ))
    assert (await store_text(historical, "exact-rewrite", [0.0, 0.0, 1.0])).event == "SUPPRESSED"

    with fixture.factory() as session:
        rows = session.scalars(select(MemoryRecord).order_by(MemoryRecord.memory_id)).all()
        assert [row.idempotency_key for row in rows] == [
            "first", "unrelated", "different-owner", "tool-rewrite", "historical",
        ]
        assert rows[0].delete_flag == "Y"
        assert rows[3].status == "active"
