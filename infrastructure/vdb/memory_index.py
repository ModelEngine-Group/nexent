# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Elasticsearch persistence and scoped retrieval for Memory records."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, Iterable, List, Optional

from nexent.memory.embedding_model import EmbeddingModelInfo
from nexent.memory.models import MemoryLayer
from nexent.vector_database.base import VectorDatabaseCore

logger = logging.getLogger("memory_index_service")
logger.setLevel(logging.INFO)


def _memory_chunk_payload(
    record: Dict[str, Any],
    embedding: List[float],
    index_name: str,
) -> Dict[str, Any]:
    """Translate a memory record into the chunk document shape used by ES.

    ``memory_id`` is an integer on the PG side; Elasticsearch ``_id`` is
    always a string, so the integer is stringified before being used as
    document id / path.
    """
    memory_id = str(record["memory_id"])
    layer = record.get("layer", "")
    is_agent_layer = layer == MemoryLayer.AGENT.value
    chunk = {
        "id": memory_id,
        "title": f"Short-term Memory {memory_id}" if is_agent_layer else f"Long-term user memory {memory_id}",
        "author": record.get("created_by"),
        "date": record.get("update_time"),
        "content": record.get("content", ""),
        "embedding_model_name": index_name,
        "embedding": embedding,
        "create_time": record.get("create_time"),
        "metadata": {
            "memory_id": memory_id,
            "tenant_id": record.get("tenant_id"),
            "user_id": record.get("user_id"),
            "agent_id": record.get("agent_id"),
            "conversation_id": record.get("conversation_id"),
            "layer": layer,
            "memory_type": record.get("memory_type"),
            "status": record.get("status"),
            "idempotency_key": record.get("idempotency_key"),
        },
    }

    return chunk


class MemoryIndexService:
    """Elasticsearch-backed index for agent short-term memory."""

    def __init__(
        self, vdb_core: Optional[VectorDatabaseCore] = None,
        *, create_core: Optional[Callable[[], VectorDatabaseCore]] = None,
    ):
        self._vdb_core = vdb_core
        self._create_core = create_core

    @property
    def vdb_core(self) -> VectorDatabaseCore:
        if self._vdb_core is None:
            if self._create_core is None:
                raise RuntimeError("Memory index requires a vector database")
            self._vdb_core = self._create_core()
        return self._vdb_core

    # ------------------------------------------------------------------ #
    # Index lifecycle                                                    #
    # ------------------------------------------------------------------ #

    def ensure_index(self, index_name: str, embedding_dim: Optional[int] = None) -> bool:
        """Create the memory index if it does not exist."""
        try:
            return self.vdb_core.create_index(index_name, embedding_dim=embedding_dim)
        except Exception:
            logger.exception("ensure_index failed for %s", index_name)
            return False

    def drop_index(self, index_name: str) -> bool:
        """Delete an entire memory index (used by tenant purge)."""
        try:
            return self.vdb_core.delete_index(index_name)
        except Exception:
            logger.exception("drop_index failed for %s", index_name)
            return False

    # ------------------------------------------------------------------ #
    # Document CRUD                                                      #
    # ------------------------------------------------------------------ #

    def index_record(
        self,
        record: Dict[str, Any],
        embedding: Optional[List[float]],
        embedding_model_info: Optional[EmbeddingModelInfo] = None,
        *, refresh: bool | str = "wait_for",
    ) -> bool:
        """Upsert a single memory record into its target index.

        Args:
            record: Serialized memory record (must include ``memory_id``,
                ``tenant_id``, ``user_id``, ``content``, etc.).
            embedding: Embedding vector; required for vector search.
            embedding_model_info: Used to resolve the index name when
                ``record["es_index_name"]`` is missing.
            refresh: ES refresh policy; False acknowledges indexing without waiting for visibility.

        Returns:
            True if the document was indexed (or already existed), False on
            transport failure.
        """
        index_name = record.get("es_index_name")
        if not index_name and embedding_model_info is not None:
            index_name = embedding_model_info.get_index_name()
        if not index_name:
            logger.warning("index_record: no index name resolved for memory_id=%s",
                           record.get("memory_id"))
            return False

        embedding_dim = (
            embedding_model_info.dimension if embedding_model_info else None
        )
        self.ensure_index(index_name, embedding_dim=embedding_dim)

        try:
            self.vdb_core.create_chunk(
                index_name=index_name,
                chunk=_memory_chunk_payload(record, embedding, index_name),
                **({"refresh": refresh} if refresh != "wait_for" else {}),
            )
            return True
        except Exception:
            logger.exception(
                "index_record: failed to index memory_id=%s into %s",
                record.get("memory_id"),
                index_name,
            )
            return False

    def update_record_status(self, memory_id: int, index_name: str, status: str) -> None:
        """Update lifecycle metadata on an indexed record without re-embedding."""
        try:
            self.vdb_core.update_chunk(index_name, str(memory_id), {"metadata": {"status": status}})
        except Exception:
            logger.exception("update_record_status failed for %s", memory_id)

    def retain_deleted_vector(self, memory_id: int, index_name: str) -> None:
        """Keep the vector for suppression and clear the retrievable plaintext."""
        try:
            self.vdb_core.update_chunk(
                index_name, str(memory_id),
                {"content": "", "metadata": {"status": "archived", "deleted": True}},
            )
        except Exception:
            # PostgreSQL remains authoritative even if the ES mirror is unavailable.
            logger.exception("retain_deleted_vector failed for %s", memory_id)

    def matches_deleted_vector(
        self, *, index_name: str, embedding: list[float], memory_ids: list[int],
        similarity: float, request_timeout: Callable[[], float],
    ) -> bool:
        """Find a cosine match only among the PostgreSQL-authorized deleted IDs."""
        from elasticsearch import NotFoundError

        for offset in range(0, len(memory_ids), 1024):
            remaining = request_timeout()
            if remaining <= 0:
                raise TimeoutError("Deleted memory lookup budget expired")
            query = {
                "knn": {
                    "field": "embedding",
                    "query_vector": embedding,
                    "k": 1,
                    "num_candidates": 50,
                    "similarity": similarity,
                    "filter": {"ids": {"values": [str(value) for value in memory_ids[offset:offset + 1024]]}},
                },
                "size": 1,
                "_source": False,
            }
            try:
                response = self.vdb_core.search(index_name=index_name, query=query, request_timeout=remaining)
            except NotFoundError as exc:
                if exc.error == "index_not_found_exception":
                    return False
                raise
            body = response.body if hasattr(response, "body") else response
            if body.get("hits", {}).get("hits"):
                return True
        return False

    def delete_record(self, memory_id: int, index_name: str) -> bool:
        """Remove a single memory document from ES."""
        try:
            return bool(self.vdb_core.delete_chunk(index_name, str(memory_id)))
        except Exception:
            logger.exception("delete_record failed for %s", memory_id)
            return False

    # ------------------------------------------------------------------ #
    # Search                                                             #
    # ------------------------------------------------------------------ #

    def search_similar(
        self,
        *,
        index_name: str,
        embedding: List[float],
        tenant_id: str,
        user_id: str,
        agent_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        top_k: int = 5,
        hybrid: bool = False,
        query_text: Optional[str] = None,
        weight_accurate: float = 0.3,
        embedding_model: Any = None,
        request_timeout: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Run a memory search scoped to the agent's isolation boundary.

        Args:
            index_name: ES index carrying the tenant's per-embedding-model
                memory chunks.
            embedding: Pre-computed query embedding used by the vector branch.
            tenant_id / user_id / agent_id: isolation keys compiled into an
                ES ``bool.filter`` so callers never see another tenant's,
                user's, or agent's memories. ``conversation_id`` is retained
                as record metadata but intentionally does not restrict agent
                memory retrieval because agent memory is shared across the
                user's conversations with the same agent.
            top_k: Maximum number of hits to return.
            hybrid: When ``True``, delegate to
                :py:meth:`ElasticSearchCore.hybrid_search` so fuzzy
                (BM25) and semantic (kNN) scores are blended. Requires a query text.
                When ``False`` (the default), behaviour is bit-for-bit
                identical to the previous release: a single kNN query.
            query_text: Raw user query, required when ``hybrid=True`` so the
                fuzzy branch has something to score against.
            weight_accurate: Weight of the fuzzy (BM25) branch in the hybrid
                combination; ignored unless ``hybrid=True``.
            embedding_model: Optional legacy adapter used only to select the vector fields.

        Returns:
            A list of normalized result dicts ready to be passed to
            ``MemoryService._to_search_result``.

        Notes:
            Elasticsearch dynamically maps string ``metadata.*`` fields to
            ``text`` (analyzed). UUID-like values get tokenized by the
            standard analyzer, so a bare ``term`` filter on
            ``metadata.tenant_id`` would never match. We therefore query
            the auto-generated ``.keyword`` sub-field for exact equality.
        """
        if not index_name or not embedding:
            return []

        isolation_filter = self._build_isolation_filter(
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=agent_id,
        )

        if hybrid:
            if not query_text:
                logger.warning("[ES_SEARCH] hybrid requested without query_text; falling back to kNN path.")
            else:
                return self._hybrid_search_similar(
                    index_name=index_name,
                    query_text=query_text,
                    embedding=embedding,
                    embedding_model=embedding_model,
                    isolation_filter=isolation_filter,
                    top_k=top_k,
                    weight_accurate=weight_accurate,
                    request_timeout=request_timeout,
                )

        return self._knn_search_similar(
            index_name=index_name,
            embedding=embedding,
            isolation_filter=isolation_filter,
            top_k=top_k,
            request_timeout=request_timeout,
        )

    # ------------------------------------------------------------------ #
    # Search helpers (split for readability and unit testing)            #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _build_isolation_filter(
        *,
        tenant_id: str,
        user_id: str,
        agent_id: Optional[str],
    ) -> List[Dict[str, Any]]:
        """Assemble the tenant + user + agent memory isolation filter."""
        must_filters: List[Dict[str, Any]] = [
            {"term": {"metadata.tenant_id.keyword": tenant_id}},
            {"term": {"metadata.user_id.keyword": user_id}},
        ]
        if agent_id is not None:
            must_filters.append({"term": {"metadata.agent_id.keyword": agent_id}})
        must_filters.append({"term": {"metadata.layer.keyword": "agent"}})
        must_filters.append({"bool": {"must_not": {"term": {"metadata.deleted": True}}}})
        return must_filters

    def _knn_search_similar(
        self,
        *,
        index_name: str,
        embedding: List[float],
        isolation_filter: List[Dict[str, Any]],
        top_k: int,
        request_timeout: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Pure kNN branch (unchanged from the previous release)."""
        query = {
            "knn": {
                "field": "embedding",
                "query_vector": list(embedding),
                "k": max(1, int(top_k)),
                "num_candidates": max(50, int(top_k) * 10),
                "filter": {"bool": {"must": isolation_filter}},
            },
            "size": max(1, int(top_k)),
        }

        try:
            response = self.vdb_core.search(index_name=index_name, query=query,
                                            **({"request_timeout": request_timeout} if request_timeout is not None else {}))
            response_body = response.body if hasattr(response, "body") else response
        except Exception:
            if request_timeout is not None:
                raise
            logger.exception("search_similar failed for %s", index_name)
            return []

        hits = (response_body or {}).get("hits", {}).get("hits", []) or []

        return [_hit_to_memory_result(hit) for hit in hits]

    def _hybrid_search_similar(
        self,
        *,
        index_name: str,
        query_text: str,
        embedding: List[float],
        embedding_model: Any,
        isolation_filter: List[Dict[str, Any]],
        top_k: int,
        weight_accurate: float,
        request_timeout: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Hybrid (BM25 + kNN) branch with the same isolation filter.

        Reuses ``ElasticSearchCore.hybrid_search``; we only widen the
        filter so the existing knowledge-base business logic is unaffected
        (the existing ``search_hybrid`` in ``vectordatabase_service`` never
        passes this ``filter`` arg).
        """
        from nexent.vector_database.elasticsearch_core import ElasticSearchCore

        vdb_core = self.vdb_core
        # DataMate / mock backends don't accept ``filter``; fall back to
        # the kNN path for them rather than risk a type error.
        if not isinstance(vdb_core, ElasticSearchCore):
            logger.warning(
                "[ES_SEARCH] hybrid requested on non-ES backend %s; "
                "falling back to kNN.",
                type(vdb_core).__name__,
            )
            return self._knn_search_similar(
                index_name=index_name,
                embedding=embedding,
                isolation_filter=isolation_filter,
                top_k=top_k,
                request_timeout=request_timeout,
            )

        vector_options = {"query_embedding": embedding}
        if request_timeout is not None:
            vector_options["request_timeout"] = request_timeout
        if embedding_model is not None:
            vector_options["embedding_model"] = embedding_model
        try:
            raw = vdb_core.hybrid_search(
                index_names=[index_name],
                query_text=query_text,
                top_k=max(1, int(top_k)),
                weight_accurate=weight_accurate,
                filter={"bool": {"must": isolation_filter}},
                **vector_options,
            )
        except TypeError:
            logger.warning("[ES_HYBRID] filtered hybrid search unavailable; using isolated kNN.")
            return self._knn_search_similar(
                index_name=index_name, embedding=embedding, isolation_filter=isolation_filter, top_k=top_k,
                request_timeout=request_timeout,
            )
        except Exception:
            if request_timeout is not None:
                raise
            logger.exception("hybrid_search failed for %s", index_name)
            return []

        results: List[Dict[str, Any]] = []
        for item in raw or []:
            document = item.get("document") or {}
            metadata = document.get("metadata") or {}
            results.append({
                "memory_id": document.get("id") or metadata.get("memory_id"),
                "content": document.get("content", ""),
                "score": float(item.get("score") or 0.0),
                "layer": metadata.get("layer", "agent"),
                "memory_type": metadata.get("memory_type", "short_term"),
                "source": "internal",
                "is_external": False,
                "metadata": metadata,
                "score_details": item.get("scores", {}),
            })

        return results


def _safe_score_preview(response_body: Any) -> Any:
    """Return a compact score summary for the ES response log line."""
    try:
        hits = (response_body or {}).get("hits", {}).get("hits", []) or []
        if not hits:
            return None
        scores = [h.get("_score") for h in hits if h.get("_score") is not None]
        if not scores:
            return None
        return {"min": min(scores), "max": max(scores)}
    except Exception:
        return None


def _hit_to_memory_result(hit: Dict[str, Any]) -> Dict[str, Any]:
    """Translate a raw ES hit into the normalized memory result shape."""
    source = hit.get("_source") or {}
    metadata = source.get("metadata") or {}

    return {
        "memory_id": hit.get("_id") or source.get("id"),
        "content": source.get("content", ""),
        "score": float(hit.get("_score") or 0.0),
        "layer": metadata.get("layer", "agent"),
        "memory_type": metadata.get("memory_type", "short_term"),
        "source": "internal",
        "is_external": False,
        "metadata": metadata,
    }
