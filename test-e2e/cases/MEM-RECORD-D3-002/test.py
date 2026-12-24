# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise Agent memory eligibility before real Elasticsearch ranking."""

import os
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from shared.postgres import apply_product_postgres_env

apply_product_postgres_env()

from contracts.constants.environment import ES_API_KEY, ES_HOST
from agentos.identity import ServicePrincipal
from infrastructure.rdb.client import db_client
from infrastructure.rdb.memory_record import MemoryRecord
from infrastructure.vdb.memory_index import MemoryIndexService
from management.services.memory.retrieval import MemoryRetrievalService
from nexent.memory.embedding_model import EmbeddingModelInfo
from nexent.memory.models import MemoryLayer, MemorySearchRequest
from nexent.vector_database.elasticsearch_core import ElasticSearchCore
from runtime.agentos.memory import preparation as memory_preparation


@pytest.fixture
def storage(monkeypatch):
    endpoint = os.environ.get("NEXENT_TEST_MEMORY_ES_URL")
    if not endpoint and not ES_HOST:
        pytest.skip("ELASTICSEARCH_HOST must address the test Elasticsearch service")
    schema = "memory_topk_" + uuid4().hex
    base_engine = db_client.engine
    engine = base_engine.execution_options(schema_translate_map={"nexent": schema})
    factory = sessionmaker(bind=engine)
    model = EmbeddingModelInfo(model_name=schema, dimension=3, base_url="", api_key="")
    core = ElasticSearchCore(endpoint or ES_HOST, "" if endpoint else ES_API_KEY)
    index = MemoryIndexService(core)
    index_name = model.get_index_name()

    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
            MemoryRecord.__table__.create(connection)
        monkeypatch.setattr(db_client, "session_maker", factory)
        yield factory, core, index, model
    finally:
        try:
            if core.client.indices.exists(index=index_name):
                assert index.drop_index(index_name)
            assert not core.client.indices.exists(index=index_name)
        finally:
            core.client.close()
            with engine.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True, if_exists=True))
            with base_engine.connect() as connection:
                assert connection.scalar(text("SELECT to_regnamespace(:schema)"), {"schema": schema}) is None


@pytest.mark.case_id("MEM-RECORD-D3-002")
@pytest.mark.stage("D3")
@pytest.mark.asyncio
async def test_top_k_uses_postgres_eligibility(storage, monkeypatch):
    factory, core, index, model = storage
    index_name = model.get_index_name()
    request = MemorySearchRequest(
        query="Workspace preference natural light",
        tenant_id="fixture-tenant", user_id="fixture-owner", agent_id="7",
        layers=[MemoryLayer.AGENT], embedding=[1.0, 0.0, 0.0], threshold=0.0, top_k=1,
    )

    def seed(status, delete_flag, indexed_status, vector):
        record = {
            "tenant_id": request.tenant_id, "user_id": request.user_id, "agent_id": request.agent_id,
            "layer": "agent", "memory_type": "short_term", "content": request.query,
            "concept_tags": [], "idempotency_key": uuid4().hex, "es_index_name": index_name,
        }
        with factory.begin() as session:
            row = MemoryRecord(**record, status=status, delete_flag=delete_flag)
            session.add(row)
            session.flush()
            memory_id = row.memory_id
        assert index.index_record(
            {**record, "memory_id": memory_id, "status": indexed_status}, vector, model, refresh=False,
        )
        return memory_id

    disabled = seed("disabled", "N", "active", [1.0, 0.0, 0.0])
    deleted = seed("archived", "Y", "active", [1.0, 0.0, 0.0])
    active = seed("active", "N", "disabled", [0.6, 0.8, 0.0])
    core.client.indices.refresh(index=index_name)

    unfiltered = index.search_similar(
        index_name=index_name, embedding=request.embedding, tenant_id=request.tenant_id,
        user_id=request.user_id, agent_id=request.agent_id, top_k=1,
    )
    assert int(unfiltered[0]["memory_id"]) in {disabled, deleted}

    management = MemoryRetrievalService(index_service=index)
    for hybrid in (False, True):
        results = await management.search(
            request.model_copy(update={"hybrid": hybrid}), embedding_model_info=model, write_hits=False,
        )
        assert [result.memory_id for result in results] == [active]
        assert results[0].metadata["status"] == "active"

    async def optional(label, operation, *args, deadline):
        if label == "prompt-memory-embedding-binding":
            return model
        return operation(*args)

    monkeypatch.setattr(memory_preparation, "optional_memory_io", optional)
    monkeypatch.setattr(
        memory_preparation, "get_memory_store_service",
        lambda: SimpleNamespace(index_service=index, embed_text=AsyncMock(return_value=request.embedding)),
    )
    results = await memory_preparation._vector_search(
        request, ServicePrincipal(request.user_id, request.tenant_id), monotonic() + 10,
    )
    assert [result.memory_id for result in results] == [active]
    assert results[0].metadata["status"] == "active"
