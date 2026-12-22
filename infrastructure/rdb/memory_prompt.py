# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and record Memory scoped to one authorized Agent conversation."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256

from contracts.constants.constants import (
    DEFAULT_EXTERNAL_PROVIDER_TOP_K,
    EXTERNAL_PROVIDER_TOP_K_KEY,
)
from nexent.memory.models import MemorySearchRequest, MemorySearchResult
from sqlalchemy import and_, or_, select

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.memory_record import MemoryRecord
from infrastructure.rdb.memory_timeline import format_source_turn_time, lock_memory_timeline, memory_database_time
from infrastructure.rdb.memory_retrieval_models import (
    MemoryLongTermVersion,
    MemoryRetrievalHit,
    MemoryUserConfig,
)
from infrastructure.rdb.memory_store import (
    MemoryStoreScopeError,
    _require_automatic_memory,
    _require_scope,
)


@dataclass(frozen=True)
class PromptMemorySettings:
    long_term_items: list[dict]
    external_top_k: int


def read_prompt_memory_settings(
    tenant_id: str, user_id: str, agent_id: int, version: int, conversation_id: int | None,
) -> PromptMemorySettings | None:
    with get_db_session() as session:
        try:
            _require_scope(session, tenant_id, user_id, agent_id, conversation_id)
            _require_automatic_memory(session, tenant_id, user_id, agent_id, version)
        except MemoryStoreScopeError:
            return None
        doc = MemoryLongTermVersion
        versions = session.execute(select(doc.scope, doc.content, doc.version_id, doc.source).where(
            doc.tenant_id == tenant_id, doc.is_active.is_(True), doc.delete_flag == "N",
            or_(and_(doc.scope == "tenant", doc.subject_id == tenant_id),
                and_(doc.scope == "user", doc.subject_id == user_id)),
        ).order_by(doc.scope, doc.version_no.desc())).all()
        items = {row.scope: {
            "scope": row.scope, "memory_level": row.scope, "memory": row.content.strip(),
            "version_id": row.version_id, "source": row.source or "manual",
        } for row in reversed(versions) if row.content and row.content.strip()}
        config = MemoryUserConfig
        value = session.scalar(select(config.config_value).where(
            config.user_id == user_id, config.config_key == EXTERNAL_PROVIDER_TOP_K_KEY, config.delete_flag == "N",
        ).order_by(config.config_id.desc()).limit(1))
        try:
            top_k = int(value)
        except (TypeError, ValueError):
            top_k = DEFAULT_EXTERNAL_PROVIDER_TOP_K
        return PromptMemorySettings([items[scope] for scope in ("tenant", "user") if scope in items], top_k)


def _active_agent_memory_query(request: MemorySearchRequest, allow_any_agent: bool):
    row = MemoryRecord
    query = select(row).where(
        row.tenant_id == request.tenant_id, row.user_id == request.user_id,
        row.layer == "agent", row.memory_type == "short_term",
        row.status == "active", row.delete_flag == "N",
    )
    if request.agent_id is not None or not allow_any_agent:
        query = query.where(row.agent_id == request.agent_id)
    return query


def read_active_agent_memory_ids(
    request: MemorySearchRequest, *, allow_any_agent: bool = False,
) -> list[int]:
    """Read eligible IDs so vector ranking cannot be crowded out by stale documents."""
    query = _active_agent_memory_query(request, allow_any_agent).with_only_columns(MemoryRecord.memory_id)
    with get_db_session() as session:
        return list(session.scalars(query).all())


def read_prompt_memory_hits(
    request: MemorySearchRequest, ids: list[int], *, allow_any_agent: bool = False,
) -> dict[int, dict]:
    """Recheck current ownership and status of vector hits against PostgreSQL."""
    if not ids:
        return {}
    query = _active_agent_memory_query(request, allow_any_agent).where(MemoryRecord.memory_id.in_(ids))
    with get_db_session() as session:
        records = session.scalars(query).all()
        return {record.memory_id: {
            "content": record.content,
            "source_turn_time": format_source_turn_time(record.source_turn_time, record.source_turn_local_time),
            "status": record.status,
            "memory_type": record.memory_type,
            "concept_tags": record.concept_tags or [],
        } for record in records}


def record_prompt_memory_hits(request: MemorySearchRequest, results: list[MemorySearchResult]) -> None:
    """Record only the local memories selected for injection into the run."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    query_hash = sha256(request.query.encode()).hexdigest()
    hits = [
        MemoryRetrievalHit(
            tenant_id=request.tenant_id, user_id=request.user_id, agent_id=request.agent_id,
            conversation_id=request.conversation_id, memory_id=result.memory_id, query_text=request.query,
            query_hash=query_hash, retrieval_score=result.score, occurred_at=now, day=now.date().isoformat(),
            create_time=memory_database_time(),
        )
        for result in results if result.memory_id is not None and not result.is_external
    ]
    if hits:
        with get_db_session() as session:
            lock_memory_timeline(session, request.tenant_id, request.user_id, shared=True)
            session.add_all(hits)
