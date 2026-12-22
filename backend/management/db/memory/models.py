# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from infrastructure.rdb.base import SCHEMA, TableBase
from sqlalchemy import (
    TIMESTAMP,
    BigInteger,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.sql import func

from infrastructure.rdb.memory_provider_models import (
    MemoryExternalIngestEventLog,
    MemoryProviderConfig,
    MemoryProviderConfigParam,
)
from infrastructure.rdb.memory_record import MemoryRecord
from infrastructure.rdb.memory_retrieval_models import (
    MemoryLongTermVersion,
    MemoryRetrievalHit,
    MemoryUserConfig,
)

__all__ = [
    "MemoryDreamingAudit",
    "MemoryDreamingDecision",
    "MemoryDreamingSchedule",
    "MemoryExternalIngestEventLog",
    "MemoryLongTermVersion",
    "MemoryProviderConfig",
    "MemoryProviderConfigParam",
    "MemoryRecord",
    "MemoryRetrievalHit",
    "MemoryUserConfig",
]


class MemoryDreamingAudit(TableBase):
    """One durable audit row per manual or scheduled Dreaming run."""

    __tablename__ = "memory_dreaming_audit_t"
    __table_args__ = (
        Index(
            "idx_memory_dreaming_audit_scope",
            "tenant_id",
            "user_id",
            "agent_id",
            "started_at",
        ),
        {"schema": SCHEMA},
    )

    run_id = Column(
        BigInteger,
        Sequence("memory_dreaming_audit_t_run_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
    )
    tenant_id = Column(String(100), nullable=False)
    user_id = Column(String(100), nullable=False)
    agent_id = Column(String(100), nullable=False)
    trigger_source = Column(String(30), nullable=False, default="manual")
    status = Column(String(30), nullable=False, default="running")
    current_phase = Column(String(30))
    started_at = Column(TIMESTAMP(timezone=False), nullable=False, server_default=func.now())
    finished_at = Column(TIMESTAMP(timezone=False))
    evidence_through = Column(
        TIMESTAMP(timezone=False),
        comment="Exclusive input boundary of a completed Dreaming run.",
    )
    light_count = Column(Integer, nullable=False, default=0)
    rem_count = Column(Integer, nullable=False, default=0)
    promoted_count = Column(Integer, nullable=False, default=0)
    deferred_count = Column(Integer, nullable=False, default=0)
    published_version_id = Column(BigInteger)
    reason = Column(String(100))
    error = Column(Text)
    lock_owner = Column(String(100), nullable=True)
    lock_until = Column(TIMESTAMP(timezone=False), nullable=True)
    available_at = Column(TIMESTAMP(timezone=False))
    retry_count = Column(Integer, nullable=False, server_default="0")
    draft = Column(JSONB(none_as_null=True))


class MemoryDreamingDecision(TableBase):
    """One normalized candidate decision produced by a Dreaming run."""

    __tablename__ = "memory_dreaming_decision_t"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "decision_order",
            name="uq_memory_dreaming_decision_run_order",
        ),
        Index("idx_memory_dreaming_decision_memory", "memory_id"),
        {"schema": SCHEMA},
    )

    decision_id = Column(
        BigInteger,
        Sequence("memory_dreaming_decision_t_decision_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
    )
    run_id = Column(
        BigInteger,
        ForeignKey(f"{SCHEMA}.memory_dreaming_audit_t.run_id", ondelete="CASCADE"),
        nullable=False,
    )
    decision_order = Column(Integer, nullable=False)
    memory_id = Column(BigInteger, nullable=False)
    score = Column(Float, nullable=False)
    noise = Column(Boolean, nullable=False, default=False)
    signal_count = Column(Integer, nullable=False, default=0)
    context_diversity = Column(Integer, nullable=False, default=0)
    evidence_ids = Column(ARRAY(String(100)), nullable=False, default=list)
    event = Column(String(20), nullable=False)
    reason = Column(String(100), nullable=False)
    archive_suggested = Column(Boolean, nullable=False, default=False)


class MemoryDreamingSchedule(TableBase):
    """Persistent automatic Dreaming schedule for one user/agent scope."""

    __tablename__ = "memory_dreaming_schedule_t"
    __table_args__ = (
        Index(
            "uq_memory_dreaming_schedule_scope",
            "tenant_id",
            "user_id",
            "agent_id",
            unique=True,
        ),
        Index(
            "idx_memory_dreaming_schedule_due",
            "enabled",
            "next_fire_at",
        ),
        {"schema": SCHEMA},
    )

    schedule_id = Column(
        BigInteger,
        Sequence("memory_dreaming_schedule_t_schedule_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
    )
    tenant_id = Column(String(100), nullable=False)
    user_id = Column(String(100), nullable=False)
    agent_id = Column(String(100), nullable=False)
    enabled = Column(Boolean, nullable=False, default=False)
    rule_type = Column(String(20), nullable=False, default="CRON")
    timezone = Column(String(100), nullable=False, default="Asia/Shanghai")
    start_at = Column(TIMESTAMP(timezone=False), nullable=False)
    cron_expr = Column(String(100))
    interval_seconds = Column(Integer)
    next_fire_at = Column(TIMESTAMP(timezone=False))
    last_fire_at = Column(TIMESTAMP(timezone=False))
    fire_count = Column(Integer, nullable=False, default=0)
