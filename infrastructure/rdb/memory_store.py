# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorized and serialized persistence for Agent short-term Memory writes."""

import json
import time
from typing import Literal
from collections.abc import Callable

from sqlalchemy import select, text

from contracts.constants.constants import ASSET_OWNER_TENANT_ID, MODEL_CONFIG_MAPPING
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationRecord
from infrastructure.rdb.conversation_state import tenant_membership_matches
from infrastructure.rdb.memory_record import MemoryRecord
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.tenant_config_record import TenantConfig


class MemoryStoreScopeError(Exception):
    """The caller cannot address the requested Agent or conversation."""


class MemoryStoreConflictError(Exception):
    """An idempotency key has already been assigned to a different scope."""


def _require_scope(session, tenant_id: str, user_id: str, agent_id: int, conversation_id: int | None) -> None:
    if not tenant_membership_matches(session, user_id, tenant_id):
        raise MemoryStoreScopeError
    if conversation_id is not None and session.scalar(select(ConversationRecord.conversation_id).where(
        ConversationRecord.conversation_id == conversation_id,
        ConversationRecord.created_by == user_id,
        ConversationRecord.delete_flag == "N",
    )) is None:
        raise MemoryStoreScopeError
    agent = session.execute(text("""
        SELECT agent_id FROM nexent.ag_tenant_agent_t
        WHERE agent_id = :agent_id AND delete_flag <> 'Y'
          AND (tenant_id = :tenant_id OR (tenant_id = :platform_tenant AND version_no > 0))
        LIMIT 1
    """), {"agent_id": agent_id, "tenant_id": tenant_id, "platform_tenant": ASSET_OWNER_TENANT_ID}).scalar()
    if agent is None:
        raise MemoryStoreScopeError


def _find(session, tenant_id: str, key: str, user_id: str, agent_id: int) -> MemoryRecord | None:
    row = session.scalar(select(MemoryRecord).where(
        MemoryRecord.tenant_id == tenant_id,
        MemoryRecord.idempotency_key == key,
        MemoryRecord.delete_flag == "N",
    ).order_by(MemoryRecord.memory_id).limit(1))
    if row is not None and (row.user_id, row.agent_id, row.layer, row.memory_type) != (
        user_id, str(agent_id), "agent", "short_term",
    ):
        raise MemoryStoreConflictError
    return row


def _lock(session, tenant_id: str, key: str) -> None:
    lock_key = json.dumps(["agent-memory", tenant_id, key], ensure_ascii=False, separators=(",", ":"))
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": lock_key})


def lock_agent_memory_scope(session, tenant_id: str, user_id: str, agent_id: str | int) -> None:
    """Order deletion and guarded writes in the same Agent memory scope."""
    lock_key = json.dumps(["agent-memory-deletion", tenant_id, user_id, str(agent_id)], ensure_ascii=False)
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": lock_key})


def _deleted_memory_matches(session, tenant_id, user_id, agent_id, content, index_name, matches_vector):
    records = session.execute(select(
        MemoryRecord.memory_id, MemoryRecord.es_index_name, (MemoryRecord.content == content).label("exact"),
    ).where(
        MemoryRecord.tenant_id == tenant_id, MemoryRecord.user_id == user_id,
        MemoryRecord.agent_id == str(agent_id), MemoryRecord.layer == "agent",
        MemoryRecord.memory_type == "short_term", MemoryRecord.delete_flag == "Y",
    )).all()
    if any(record.exact for record in records):
        return True
    compatible_ids = [record.memory_id for record in records if record.es_index_name == index_name]
    return bool(compatible_ids and matches_vector(compatible_ids))


def find_existing_memory(
    tenant_id: str, user_id: str, agent_id: int, conversation_id: int | None, key: str, content: str,
    *, agent_version_no: int | None = None,
) -> int | None:
    with get_db_session() as session:
        _require_scope(session, tenant_id, user_id, agent_id, conversation_id)
        _require_automatic_memory(session, tenant_id, user_id, agent_id, agent_version_no)
        row = _find(session, tenant_id, key, user_id, agent_id)
        return row.memory_id if row is not None and row.content == content else None


def _require_automatic_memory(session, tenant_id, user_id, agent_id, agent_version_no=None):
    rows = session.execute(text("""
        SELECT config_key, config_value FROM nexent.memory_user_config_t
        WHERE user_id = :user_id AND delete_flag = 'N'
          AND config_key IN ('MEMORY_SWITCH', 'DISABLE_AGENT_ID', 'DISABLE_USERAGENT_ID')
        ORDER BY config_id
    """), {"user_id": user_id}).all()
    enabled = True
    disabled = set()
    for key, value in rows:
        if key == "MEMORY_SWITCH":
            enabled = value == "Y"
        else:
            disabled.add(value)
    if not enabled or str(agent_id) in disabled:
        raise MemoryStoreScopeError("Automatic memory is disabled")
    tenant_switch = session.scalar(select(TenantConfig.config_value).where(
        TenantConfig.tenant_id == tenant_id,
        TenantConfig.config_key == "TENANT_MEMORY_SWITCH",
        TenantConfig.delete_flag == "N",
    ).order_by(TenantConfig.tenant_config_id.desc()).limit(1))
    if tenant_switch is not None and tenant_switch != "Y":
        raise MemoryStoreScopeError("Tenant automatic memory is disabled")
    agent_switch = session.execute(text("""
        SELECT enable_memory FROM nexent.ag_tenant_agent_t
        WHERE agent_id = :agent_id AND delete_flag = 'N'
          AND (tenant_id = :tenant_id OR (tenant_id = :platform_tenant AND version_no > 0))
          AND version_no = COALESCE(:version_no, (
              SELECT COALESCE(current_version_no, 0) FROM nexent.ag_tenant_agent_t
              WHERE agent_id = :agent_id AND version_no = 0 AND delete_flag = 'N'
                AND tenant_id IN (:tenant_id, :platform_tenant)
              ORDER BY CASE WHEN tenant_id = :tenant_id THEN 0 ELSE 1 END LIMIT 1
          ))
        ORDER BY CASE WHEN tenant_id = :tenant_id THEN 0 ELSE 1 END LIMIT 1
    """), {"agent_id": agent_id, "tenant_id": tenant_id,
             "platform_tenant": ASSET_OWNER_TENANT_ID, "version_no": agent_version_no}).first()
    if agent_switch is None or agent_switch[0] is False:
        raise MemoryStoreScopeError("Agent automatic memory is disabled")


def write_agent_memory(
    tenant_id: str, user_id: str, agent_id: int, conversation_id: int | None, key: str, content: str, index_name: str,
    *, deadline: float | None = None, agent_version_no: int | None = None,
    matches_deleted_vector: Callable[[list[int]], bool] | None = None,
) -> tuple[int | None, str]:
    with get_db_session() as session:
        lock_agent_memory_scope(session, tenant_id, user_id, agent_id)
        _lock(session, tenant_id, key)
        _require_scope(session, tenant_id, user_id, agent_id, conversation_id)
        row = _find(session, tenant_id, key, user_id, agent_id)
        if deadline is not None:
            _require_automatic_memory(session, tenant_id, user_id, agent_id, agent_version_no)
            if time.monotonic() >= deadline:
                raise TimeoutError("Memory write budget expired")
        if row is not None and row.content == content:
            return row.memory_id, "UNCHANGED"
        if matches_deleted_vector is not None and _deleted_memory_matches(
            session, tenant_id, user_id, agent_id, content, index_name, matches_deleted_vector,
        ):
            return None, "SUPPRESSED"
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("Memory write budget expired")
        if row is not None:
            row.content = content
            row.es_index_name = index_name
            row.updated_by = user_id
            return row.memory_id, "UPDATE"
        row = MemoryRecord(
            tenant_id=tenant_id, user_id=user_id, agent_id=str(agent_id),
            conversation_id=str(conversation_id) if conversation_id is not None else None,
            idempotency_key=key, content=content, es_index_name=index_name, layer="agent", memory_type="short_term",
            status="active", delete_flag="N", created_by=user_id, updated_by=user_id, concept_tags=[],
        )
        session.add(row)
        session.flush()
        return row.memory_id, "ADD"


def mirror_current_memory(
    tenant_id: str, key: str, memory_id: int, content: str, index_name: str, publish: Callable[[dict], bool],
    *, deadline: float | None = None, agent_scope: tuple[str, int] | None = None,
) -> bool:
    with get_db_session() as session:
        if agent_scope is not None:
            lock_agent_memory_scope(session, tenant_id, *agent_scope)
        _lock(session, tenant_id, key)
        row = session.scalar(select(MemoryRecord).where(
            MemoryRecord.memory_id == memory_id,
            MemoryRecord.tenant_id == tenant_id,
            MemoryRecord.idempotency_key == key,
            MemoryRecord.content == content,
            MemoryRecord.es_index_name == index_name,
            MemoryRecord.delete_flag == "N",
        ))
        if row is None:
            return False
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("Memory index budget expired")
        return publish(as_dict(row))


def read_memory_model_id(tenant_id: str, modality: Literal["embedding", "llm"]) -> int | None:
    with get_db_session() as session:
        value = session.scalar(select(TenantConfig.config_value).where(
            TenantConfig.tenant_id == tenant_id,
            TenantConfig.config_key == MODEL_CONFIG_MAPPING[modality],
            TenantConfig.delete_flag == "N",
        ).order_by(TenantConfig.tenant_config_id.desc()).limit(1))
    try:
        model_id = int(value)
    except (TypeError, ValueError):
        return None
    return model_id if model_id > 0 else None


def read_memory_embedding_model_id(tenant_id: str) -> int | None:
    return read_memory_model_id(tenant_id, "embedding")


def automatic_memory_allowed(tenant_id: str, user_id: str, agent_id: int, version_no: int) -> bool:
    with get_db_session() as session:
        try:
            _require_scope(session, tenant_id, user_id, agent_id, None)
            _require_automatic_memory(session, tenant_id, user_id, agent_id, version_no)
        except MemoryStoreScopeError:
            return False
        return True


def read_owned_stored_memory(tenant_id: str, user_id: str, agent_id: int, conversation_id: int,
                             memory_id: int, *, agent_version_no: int | None = None) -> dict | None:
    """Authorize an active Agent short-term record before provider delivery."""
    with get_db_session() as session:
        try:
            _require_scope(session, tenant_id, user_id, agent_id, conversation_id)
            _require_automatic_memory(session, tenant_id, user_id, agent_id, agent_version_no)
        except MemoryStoreScopeError:
            return None
        row = session.scalar(select(MemoryRecord).where(
            MemoryRecord.memory_id == memory_id, MemoryRecord.tenant_id == tenant_id,
            MemoryRecord.user_id == user_id, MemoryRecord.agent_id == str(agent_id),
            MemoryRecord.layer == "agent", MemoryRecord.memory_type == "short_term",
            MemoryRecord.status == "active", MemoryRecord.delete_flag == "N",
        ))
        return {**as_dict(row), "conversation_id": str(conversation_id)} if row is not None else None
