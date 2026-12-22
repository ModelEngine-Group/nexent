# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for ``management.services.memory.index`` (Phase 2).

Focus: the hybrid (BM25 + kNN) branch of ``MemoryIndexService.search_similar``.
The pure-kNN branch is exercised end-to-end through the retrieval service
tests in :mod:`test_memory_retrieval_service`.
"""

from infrastructure.vdb.memory_index import _memory_chunk_payload
from infrastructure.vdb.memory_index import _safe_score_preview
from test.common.contract_stubs import install_business_constant_stubs
import sys
import types
from unittest.mock import MagicMock

import pytest


# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
sys.path.insert(
    0,
    __import__("os").path.join(__import__("os").path.dirname(__file__), "../../.."),
)


# ---------------------------------------------------------------------------
# Stubs for the SDK / project modules pulled in by ``memory_index_service``
# ---------------------------------------------------------------------------
nexent_pkg = types.ModuleType("nexent")
memory_pkg = types.ModuleType("nexent.memory")
memory_pkg.__path__ = []

embedding_model_pkg = types.ModuleType("nexent.memory.embedding_model")


class _FakeEmbeddingModelInfo:
    """Stand-in for the SDK dataclass that lets tests build deterministic
    ``get_index_name()`` values without going to the network."""

    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)

    def get_index_name(self) -> str:
        repo = getattr(self, "model_repo", "") or ""
        name = getattr(self, "model_name", "")
        dim = getattr(self, "dimension", 0)
        if repo:
            return f"mem_{repo}_{name}_{dim}"
        return f"mem_{name}_{dim}"


embedding_model_pkg.EmbeddingModelInfo = _FakeEmbeddingModelInfo
memory_pkg.embedding_model = embedding_model_pkg
sys.modules["nexent.memory.embedding_model"] = embedding_model_pkg

memory_models = types.ModuleType("nexent.memory.models")


class _Singleton:
    def __init__(self, name, value):
        self.name = name
        self.value = value


class MemoryLayer:
    AGENT = _Singleton("agent", "agent")
    _registry = {"agent": AGENT}

    def __new__(cls, value):
        inst = cls._registry.get(value)
        if inst is None:
            raise ValueError(value)
        return inst


memory_models.MemoryLayer = MemoryLayer
memory_pkg.models = memory_models
sys.modules["nexent.memory.models"] = memory_models

sys.modules["nexent.memory"] = memory_pkg


vector_db_pkg = types.ModuleType("nexent.vector_database")
vector_db_pkg.__path__ = []
vector_db_base = types.ModuleType("nexent.vector_database.base")


class VectorDatabaseCore:
    """Abstract stand-in; ``memory_index_service`` only references the type."""

    pass


vector_db_base.VectorDatabaseCore = VectorDatabaseCore
vector_db_pkg.base = vector_db_base
sys.modules["nexent.vector_database.base"] = vector_db_base

vector_db_es_core = types.ModuleType("nexent.vector_database.elasticsearch_core")


class ElasticSearchCore(VectorDatabaseCore):
    pass


vector_db_es_core.ElasticSearchCore = ElasticSearchCore
vector_db_pkg.elasticsearch_core = vector_db_es_core
sys.modules["nexent.vector_database.elasticsearch_core"] = vector_db_es_core

sys.modules["nexent.vector_database"] = vector_db_pkg
sys.modules["nexent"] = nexent_pkg


# ---------------------------------------------------------------------------
# Stub project modules that ``memory_index_service`` imports
# ---------------------------------------------------------------------------
consts_pkg = types.ModuleType("consts")
consts_const = types.ModuleType("contracts.constants.environment")


class _VectorDatabaseType:
    ELASTICSEARCH = "elasticsearch"


consts_const.VectorDatabaseType = _VectorDatabaseType
consts_pkg.const = consts_const
sys.modules["consts"] = consts_pkg
sys.modules["contracts.constants.environment"] = consts_const
install_business_constant_stubs(consts_const)

vdb_service = types.ModuleType("management.services.knowledge_base.service")


def _fake_get_vector_db_core(db_type=None, tenant_id=None):
    return MagicMock(name="fake_vdb_core")


vdb_service.get_vector_db_core = _fake_get_vector_db_core

services_pkg = types.ModuleType("services")
services_pkg.vectordatabase_service = vdb_service
sys.modules["services"] = services_pkg
sys.modules["management.services.knowledge_base.service"] = vdb_service


from management.services.memory import index as memory_index_service  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def service():
    """Return a fresh ``MemoryIndexService`` whose ``vdb_core`` is a MagicMock
    that ``isinstance(..., ElasticSearchCore)`` evaluates to True so the
    hybrid branch is reachable."""
    fake_vdb = ElasticSearchCore()  # real subclass, so isinstance passes
    fake_vdb.search = MagicMock(name="vdb.search")
    fake_vdb.hybrid_search = MagicMock(name="vdb.hybrid_search", return_value=[])
    fake_vdb.create_index = MagicMock(name="vdb.create_index", return_value=True)
    fake_vdb.create_chunk = MagicMock(name="vdb.create_chunk", return_value=True)
    fake_vdb.update_chunk = MagicMock(name="vdb.update_chunk")
    fake_vdb.delete_index = MagicMock(name="vdb.delete_index", return_value=True)
    fake_vdb.delete_chunk = MagicMock(name="vdb.delete_chunk", return_value=True)
    svc = memory_index_service.MemoryIndexService(vdb_core=fake_vdb)
    return svc


@pytest.fixture
def embedding():
    return [0.1] * 4


def _es_response(hits):
    """Build a minimal raw ES response payload."""
    return {
        "hits": {
            "total": {"value": len(hits), "relation": "eq"},
            "hits": hits,
        }
    }


def _es_hit(memory_id, content, score, layer="agent", status="active"):
    return {
        "_id": str(memory_id),
        "_score": score,
        "_source": {
            "id": str(memory_id),
            "content": content,
            "metadata": {
                "memory_id": str(memory_id),
                "tenant_id": "tn",
                "user_id": "u1",
                "agent_id": "a1",
                "layer": layer,
                "memory_type": "short_term",
                "status": status,
            },
        },
    }


# ---------------------------------------------------------------------------
# Pure-kNN branch (regression for the hybrid refactor)
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Hybrid branch
# ---------------------------------------------------------------------------
def test_hybrid_branch_delegates_with_isolation_filter(service, embedding):
    """When hybrid=True the function must reuse ``vdb_core.hybrid_search``
    and inject the agent-scope ``filter`` so cross-tenant leaks remain
    impossible."""
    service.vdb_core.hybrid_search.return_value = [
        {
            "index": "mem_baai_bge-m3_1024",
            "score": 0.85,
            "scores": {"accurate_score": 0.9, "semantic_score": 0.8},
            "document": {
                "id": "9",
                "content": "hybrid winner",
                "metadata": {
                    "memory_id": "9",
                    "tenant_id": "tn",
                    "user_id": "u1",
                    "agent_id": "a1",
                    "layer": "agent",
                    "memory_type": "short_term",
                    "status": "active",
                },
            },
        },
    ]

    fake_model = MagicMock(name="embedding_model")
    results = service.search_similar(
        index_name="mem_baai_bge-m3_1024",
        embedding=embedding,
        tenant_id="tn",
        user_id="u1",
        agent_id="a1",
        conversation_id="c1",
        eligible_ids=[9],
        top_k=5,
        hybrid=True,
        query_text="hello",
        weight_accurate=0.7,
        embedding_model=fake_model,
    )

    service.vdb_core.hybrid_search.assert_called_once()
    kwargs = service.vdb_core.hybrid_search.call_args.kwargs

    assert kwargs["index_names"] == ["mem_baai_bge-m3_1024"]
    assert kwargs["query_text"] == "hello"
    assert kwargs["embedding_model"] is fake_model
    assert kwargs["weight_accurate"] == 0.7

    isolation = kwargs["filter"]["bool"]["must"]
    paths = [next(iter(f["term"])) for f in isolation if "term" in f]
    assert {"ids": {"values": ["9"]}} in isolation
    assert "metadata.tenant_id.keyword" in paths
    assert "metadata.user_id.keyword" in paths
    assert "metadata.agent_id.keyword" in paths
    assert "metadata.conversation_id.keyword" not in paths
    assert "metadata.layer.keyword" in paths

    assert len(results) == 1
    assert results[0]["memory_id"] == "9"
    assert results[0]["content"] == "hybrid winner"
    assert results[0]["score_details"] == {
        "accurate_score": 0.9,
        "semantic_score": 0.8,
    }
    # The kNN branch must not have been invoked.
    service.vdb_core.search.assert_not_called()


def test_memory_chunk_payload_uses_layer_specific_title_and_metadata():
    agent_record = {
        "memory_id": 7,
        "layer": "agent",
        "created_by": "user",
        "update_time": "2026-07-26T12:00:00",
        "content": "agent memory",
        "create_time": "2026-07-26T11:00:00",
        "tenant_id": "tn",
        "user_id": "u1",
        "agent_id": "a1",
        "conversation_id": "c1",
        "memory_type": "short_term",
        "status": "active",
        "idempotency_key": "idem-7",
    }
    agent_chunk = _memory_chunk_payload(
        agent_record, [0.1, 0.2], "memory-index"
    )

    assert agent_chunk["title"] == "Short-term Memory 7"
    assert agent_chunk["embedding_model_name"] == "memory-index"
    assert agent_chunk["embedding"] == [0.1, 0.2]
    assert agent_chunk["metadata"] == {
        "memory_id": "7",
        "tenant_id": "tn",
        "user_id": "u1",
        "agent_id": "a1",
        "conversation_id": "c1",
        "layer": "agent",
        "memory_type": "short_term",
        "status": "active",
        "idempotency_key": "idem-7",
    }

    user_chunk = _memory_chunk_payload(
        {"memory_id": 8, "layer": "user"}, None, "memory-index"
    )
    assert user_chunk["title"] == "Long-term user memory 8"
    assert user_chunk["content"] == ""
    assert user_chunk["author"] is None


def test_lazy_vdb_core_and_singleton_accessor(mocker):
    memory_index_service.reset_memory_index_service()
    fake_vdb = MagicMock(name="lazy_vdb")
    get_core = mocker.patch.object(
        memory_index_service, "get_vector_db_core", return_value=fake_vdb
    )

    service = memory_index_service.MemoryIndexService()
    assert service.vdb_core is fake_vdb
    assert service.vdb_core is fake_vdb
    get_core.assert_called_once_with(memory_index_service.VectorDatabaseType.ELASTICSEARCH)

    first = memory_index_service.get_memory_index_service()
    second = memory_index_service.get_memory_index_service()
    assert first is second
    memory_index_service.reset_memory_index_service()
    assert memory_index_service.get_memory_index_service() is not first
    memory_index_service.reset_memory_index_service()


def test_safe_score_preview_handles_empty_none_and_invalid_responses():
    assert _safe_score_preview({}) is None
    assert _safe_score_preview(
        {"hits": {"hits": [{"_score": None}]}}
    ) is None
    assert _safe_score_preview(
        {"hits": {"hits": [{"_score": 0.2}, {"_score": 0.8}]}}
    ) == {"min": 0.2, "max": 0.8}

    class BrokenResponse:
        def get(self, _key):
            raise RuntimeError("invalid response")

    assert _safe_score_preview(BrokenResponse()) is None


@pytest.mark.parametrize("failure", [None, RuntimeError("index unavailable")])
def test_update_record_status_only_patches_status(service, failure):
    service.vdb_core.update_chunk.side_effect = failure

    service.update_record_status(9, "mem_index", "disabled")

    service.vdb_core.update_chunk.assert_called_once_with("mem_index", "9", {"metadata": {"status": "disabled"}})
    service.vdb_core.create_chunk.assert_not_called()


def test_knn_uses_eligible_ids_as_a_prefilter(service, embedding):
    service.vdb_core.search.return_value = _es_response([])
    service.search_similar(
        index_name="memory", embedding=embedding, tenant_id="tn", user_id="u1",
        eligible_ids=[21, 34], top_k=1,
    )

    query = service.vdb_core.search.call_args.kwargs["query"]
    assert {"ids": {"values": ["21", "34"]}} in query["knn"]["filter"]["bool"]["must"]
    assert query["knn"]["k"] == query["size"] == 1
