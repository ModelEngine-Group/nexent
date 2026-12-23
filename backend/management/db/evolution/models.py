# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Task-owned immutable candidates and their evaluation history."""

from sqlalchemy import BigInteger, Column, Index, Integer, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import JSONB

from infrastructure.rdb.base import SCHEMA, TableBase


class DiagnosisHistory(TableBase):
    __tablename__ = "diagnosis_history_t"
    __table_args__ = (
        Index("ix_diagnosis_history_owner", "tenant_id", "created_by", "history_id"),
        {"schema": SCHEMA},
    )

    history_id = Column(Integer, primary_key=True, comment="One explicitly submitted diagnosis")
    tenant_id = Column(String(100), nullable=False, comment="Tenant at submission")
    summary = Column(JSONB, nullable=False, comment="Counts only, for the private history list")
    snapshot = Column(JSONB, nullable=False, comment="Request and report, without archive bodies")


class EvolutionTask(TableBase):
    __tablename__ = "evolution_task_t"
    __table_args__ = (
        Index("ix_evo_task_created_by_create_time", "tenant_id", "created_by", "create_time"),
        Index(
            "ix_evo_task_conversation_id_assistant_message_id",
            "tenant_id",
            "conversation_id",
            "assistant_message_id",
        ),
        {"schema": SCHEMA},
    )

    task_id = Column(Integer, primary_key=True, comment="Stable task identifier")
    tenant_id = Column(String(100), nullable=False, comment="Tenant that owns this record")
    title = Column(String(100), nullable=False, comment="Short title for the task center")
    kind = Column(String(30), nullable=False, comment="Offline experiment or online suggestion")
    trigger = Column(String(30), comment="How an online reply was selected")
    status = Column(String(30), nullable=False, comment="Current computation state")
    source_evaluation_id = Column(BigInteger, comment="Original report that supplied the form")
    agent_id = Column(Integer, comment="Root agent identity")
    base_version = Column(Integer, comment="Frozen published version")
    conversation_id = Column(Integer, comment="Private online conversation")
    assistant_message_id = Column(Integer, comment="Root assistant reply")
    source_run_id = Column(String(32), comment="Admitted run associated with the reply")
    source_epoch = Column(Integer, comment="Conversation opt-in period at admission")
    selected_candidate_id = Column(Integer, comment="Last candidate accepted by full validation")
    objective = Column(Text, comment="Optional improvement goal")
    max_rounds = Column(Integer, nullable=False, comment="Maximum generation rounds")
    batch_size = Column(Integer, nullable=False, comment="Maximum issues selected per round")
    max_agent_runs = Column(Integer, comment="Execution budget including multi-turn prefixes")
    consumed_runs = Column(
        Integer, default=0, nullable=False, comment="Number of agent calls already consumed"
    )
    stop_reason = Column(String(64), comment="Machine-readable termination reason")
    snapshot = Column(JSONB, nullable=False, comment="Frozen settings and references to private material")
    suggestion = Column(JSONB, comment="Online diagnosis and source revision")


class EvolutionAttempt(TableBase):
    __tablename__ = "evolution_attempt_t"
    __table_args__ = (
        Index("ix_evo_attempt_attempt_no", "task_id", "attempt_no"),
        {"schema": SCHEMA},
    )

    attempt_id = Column(Integer, primary_key=True, comment="Stable attempt identifier")
    tenant_id = Column(String(100), nullable=False, comment="Tenant that owns this record")
    task_id = Column(Integer, nullable=False, comment="Owning task")
    attempt_no = Column(Integer, nullable=False, comment="Task-local order starting at zero for the baseline")
    parent_id = Column(Integer, comment="Actual parent candidate used for this attempt")
    phase = Column(String(30), nullable=False, comment="Current or last execution phase")
    result = Column(String(30), comment="Final comparison outcome")
    issue_ref = Column(Text, comment="Object key for the diagnosis")
    target_ids = Column(JSONB, nullable=False, comment="Scored target case identifiers")
    report_refs = Column(JSONB, nullable=False, comment="Report references by execution phase")
    decision = Column(JSONB, comment="Diagnosis, chosen edit and comparison evidence")
    run_count = Column(Integer, default=0, nullable=False, comment="Agent runs consumed in this attempt")
    start_time = Column(TIMESTAMP, comment="Beginning of this attempt")
    end_time = Column(TIMESTAMP, comment="Completion time")


class EvolutionCandidate(TableBase):
    __tablename__ = "evolution_candidate_t"
    __table_args__ = (
        Index("ix_evo_candidate_attempt_id", "attempt_id"),
        {"schema": SCHEMA},
    )

    candidate_id = Column(Integer, primary_key=True, comment="Stable candidate identifier")
    tenant_id = Column(String(100), nullable=False, comment="Tenant that owns this record")
    attempt_id = Column(Integer, nullable=False, comment="Attempt that produced this candidate")
    content_digest = Column(String(71), nullable=False, comment="Digest of the full change set")
    status = Column(String(30), nullable=False, comment="Review and release state")
    approved_by = Column(String(100), comment="Approving user identifier")
    approved_at = Column(TIMESTAMP, comment="Time of approval")
    published_version = Column(Integer, comment="Published agent version")
    delta_ref = Column(Text, nullable=False, comment="Storage key of the edit relative to the parent")
    cumulative_diff_ref = Column(
        Text, nullable=False, comment="Storage key of effective changes from baseline"
    )
    validation = Column(JSONB, comment="Bound target, phase reports and validation summary")
    approved_target = Column(JSONB, comment="Approved resource destination and expected version")
    release = Column(JSONB, comment="Actual publication or binding receipt")
    release_note = Column(Text, comment="Release note or rejection reason")
