# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Small execution projections and independently refreshed statistics."""

from typing import ClassVar

from sqlalchemy import (
    TIMESTAMP,
    BigInteger,
    Boolean,
    Column,
    Double,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID

# isort: split
from infrastructure.rdb.base import SCHEMA, TableBase


class TrajectoryExecution(TableBase):
    __tablename__ = "trajectory_execution_t"
    __table_args__ = (
        Index(
            "idx_trajectory_conversation_turn",
            "conversation_id",
            text("turn_no DESC"),
            postgresql_where=text("delete_flag = 'N'"),
        ),
        Index(
            "idx_trajectory_agent_started",
            "agent_id",
            text("started_at DESC"),
            "trajectory_id",
        ),
        Index("idx_trajectory_started", text("started_at DESC"), "trajectory_id"),
        Index("idx_trajectory_models", "models", postgresql_using="gin"),
        {"schema": SCHEMA},
    )
    trajectory_id = Column(
        UUID(as_uuid=False),
        primary_key=True,
        comment="Stable root execution UUID shared with OTLP",
    )
    conversation_id = Column(
        Integer, nullable=False, comment="Existing conversation business identifier"
    )
    source_run_id = Column(
        String(32), nullable=True,
        comment="AgentOS logical run shared by archived execution segments for one business reply",
    )
    legacy_tenant_id = Column(String(100), comment="Tenant of the verified historical archive receipt")
    legacy_user_message_id = Column(Integer, comment="Original user message from a unique historical capture")
    legacy_assistant_message_id = Column(Integer, comment="Sole matching legacy reply for read-only display")
    turn_no = Column(
        Integer,
        nullable=False,
        comment="Serialized execution order; zero denotes a historical placeholder",
    )
    agent_id = Column(Integer, comment="Actual root Agent for this execution")
    agent_version_no = Column(
        Integer, comment="Captured root Agent version; zero is a draft"
    )
    models = Column(
        ARRAY(String(100)),
        nullable=False,
        server_default=text("'{}'"),
        comment="Distinct physical model names, at most 1000 values",
    )
    status = Column(
        String(30),
        nullable=False,
        comment="Capture availability or terminal business result",
    )
    execution_status = Column(
        String(30), comment="Original execution outcome, independent of archive availability",
    )
    capture_status = Column(
        String(30), comment="Verified archive availability, including incomplete, corrupt and expired",
    )
    step_index_state = Column(
        String(20), comment="Projection state: pending, ready, failed, revoking or excluded",
    )
    publication_no = Column(
        BigInteger, comment="Published execution revision within its conversation manifest",
    )
    confirmed_sha256 = Column(
        String(64), comment="Checksum of the confirmed OTLP archive prefix",
    )
    index_version = Column(
        Integer, comment="Schema and extraction version of the last committed step projection",
    )
    indexed_at = Column(
        TIMESTAMP(timezone=True), comment="Completion time of the last committed step projection",
    )
    started_at = Column(
        TIMESTAMP(timezone=True), comment="Observed execution start in UTC"
    )
    finished_at = Column(
        TIMESTAMP(timezone=True), comment="Observed execution finish in UTC"
    )
    duration_ms = Column(
        Double, comment="Root elapsed milliseconds, never a sum of child spans"
    )
    input_tokens = Column(
        BigInteger,
        comment="Input tokens; NULL if any model call has unknown input usage",
    )
    output_tokens = Column(
        BigInteger,
        comment="Output tokens; NULL if any model call has unknown output usage",
    )
    ttft_samples = Column(
        ARRAY(Double),
        comment="Verified model TTFT values in ms including zero; NULL pending, empty array for no samples",
    )
    total_tokens = Column(
        BigInteger,
        comment="Total tokens; NULL if any model call has unknown total usage",
    )


class TrajectoryStep(TableBase):
    """Rebuildable original-node facts; never store message bodies or tool arguments."""

    __tablename__ = "trajectory_step_t"
    __table_args__ = (
        Index(
            "idx_trajectory_step_order",
            "tenant_id", "trajectory_id", "step_order", "node_id",
            postgresql_where=text("delete_flag = 'N'"),
        ),
        Index(
            "idx_trajectory_step_agent_tool",
            "tenant_id", "agent_id", "agent_version_no", "tool_name", text("started_at DESC"), "trajectory_id",
            postgresql_where=text("delete_flag = 'N'"),
        ),
        Index(
            "idx_trajectory_step_tool",
            "tenant_id", "tool_name", text("started_at DESC"), "trajectory_id",
            postgresql_where=text("delete_flag = 'N'"),
        ),
        {"schema": SCHEMA},
    )

    step_id = Column(
        UUID(as_uuid=False), primary_key=True, comment="Technical identifier of the derived step row",
    )
    tenant_id = Column(
        String(100), nullable=False, comment="Tenant that owned the archive at indexing time",
    )
    trajectory_id = Column(
        UUID(as_uuid=False), nullable=False, comment="Execution containing the original business node",
    )
    node_id = Column(
        String(512), nullable=False, comment="Unfolded node identity within the execution",
    )
    trace_id = Column(
        String(64), nullable=False, comment="Original trace identifier for evidence verification",
    )
    span_id = Column(
        String(64), nullable=False, comment="Original span identifier for evidence verification",
    )
    parent_node_id = Column(
        String(512), comment="Original parent node when available",
    )
    step_order = Column(
        Integer, nullable=False, comment="Zero-based order in the parsed execution",
    )
    agent_id = Column(
        Integer, comment="Actual owning Agent, including a child Agent",
    )
    agent_version_no = Column(
        Integer, comment="Captured version, zero for draft and null if unknown",
    )
    node_kind = Column(
        String(20), nullable=False, comment="Agent, model, tool or rejection phase",
    )
    tool_name = Column(
        String(256), comment="Tool identifier on a dispatched call or rejection",
    )
    skill_id = Column(
        String(128), comment="Bound skill identifier when available",
    )
    call_id = Column(
        String(128), comment="Local tool invocation identifier",
    )
    request_id = Column(
        String(128), comment="Related model request identifier",
    )
    step_status = Column(
        String(30), nullable=False, comment="Normalized business result of this operation",
    )
    error_code = Column(
        String(64), comment="Allowlisted diagnostic category without the original error message",
    )
    dispatched = Column(
        Boolean, nullable=False, comment="Whether a business tool was actually invoked",
    )
    recovered_by = Column(
        String(512), comment="Node that later recovered this failure in the same execution",
    )
    same_target = Column(
        Boolean, comment="Same known target as the previous attempt, null when unknown",
    )
    parameters_changed = Column(
        Boolean, comment="Whether complete invocation arguments changed, null when unknown",
    )
    result_changed = Column(
        Boolean, comment="Whether complete tool results changed, null when unknown",
    )
    evidence_complete = Column(
        Boolean, nullable=False, comment="Complete execution coverage without known gaps for this node",
    )
    started_at = Column(
        TIMESTAMP(timezone=True), comment="Recorded start time of the source step",
    )
    duration_ms = Column(
        Double, comment="Recorded step duration in milliseconds",
    )


class TrajectoryStepReplica(TableBase):
    """Small, durable delivery receipts; never copy step content into the queue."""

    __tablename__ = "trajectory_step_replica_t"
    __table_args__ = (
        Index("idx_trajectory_replica_source", "target_id", "tenant_id", "trajectory_id", "source_indexed_at"),
        {"schema": SCHEMA},
    )

    replica_id = Column(
        UUID(as_uuid=False), primary_key=True,
        comment="Immutable identifier for a destination, tenant, execution and step publication",
    )
    target_id = Column(
        String(64), nullable=False,
        comment="Digest identifying the provider and its physical index generation",
    )
    tenant_id = Column(
        String(100), nullable=False,
        comment="Tenant that owns this external copy, retained for scoped deletion",
    )
    trajectory_id = Column(
        UUID(as_uuid=False), nullable=False,
        comment="Source execution, retained after local expiry or compaction",
    )
    source_indexed_at = Column(
        TIMESTAMP(timezone=True), nullable=False,
        comment="Exact committed timestamp of the local step revision",
    )
    confirmed_at = Column(
        TIMESTAMP(timezone=True), nullable=True,
        comment="Search visibility acknowledged by the provider, null while pending",
    )
    lease_token = Column(
        UUID(as_uuid=False), nullable=True,
        comment="Token for rejecting a stale worker acknowledgement",
    )
    retry_at = Column(
        TIMESTAMP(timezone=True), nullable=True,
        comment="Earliest reclaim time for an interrupted operation",
    )


class TrajectoryStatistics(TableBase):
    __tablename__ = "trajectory_statistics_t"
    __table_args__: ClassVar[dict] = {"schema": SCHEMA}
    statistics_id = Column(
        UUID(as_uuid=False),
        primary_key=True,
        comment="UUID deterministically derived from scope",
    )
    scope_type = Column(
        String(30), nullable=False, comment="Statistics scope: tenant or global"
    )
    scope_id = Column(
        String(100),
        nullable=False,
        comment="Tenant identifier or global scope identifier",
    )
    conversation_count = Column(
        BigInteger,
        comment="All active conversations including uncaptured conversations",
    )
    execution_count = Column(
        BigInteger, comment="Actual executions excluding turn-zero placeholders"
    )
    duration_sum_ms = Column(
        Double, comment="Sum of known readable root execution durations"
    )
    duration_mean_ms = Column(Double, comment="Mean over known execution durations")
    duration_sample_count = Column(
        BigInteger, comment="Number of valid execution duration samples"
    )
    duration_p50_ms = Column(
        Double, comment="Execution duration percentile 50 with linear interpolation"
    )
    duration_p90_ms = Column(
        Double, comment="Execution duration percentile 90 with linear interpolation"
    )
    duration_p99_ms = Column(
        Double, comment="Execution duration percentile 99 with linear interpolation"
    )
    conversation_duration_p50_ms = Column(
        Double, comment="Percentile 50 of complete per-conversation duration sums"
    )
    conversation_duration_p90_ms = Column(
        Double, comment="Percentile 90 of complete per-conversation duration sums"
    )
    conversation_duration_p99_ms = Column(
        Double, comment="Percentile 99 of complete per-conversation duration sums"
    )
    conversation_duration_sample_count = Column(
        BigInteger, comment="Number of valid conversation duration sums"
    )
    ttft_p50_ms = Column(
        Double, comment="Model first-token percentile 50 from verified OTLP files"
    )
    ttft_p90_ms = Column(
        Double, comment="Model first-token percentile 90 from verified OTLP files"
    )
    ttft_p99_ms = Column(
        Double, comment="Model first-token percentile 99 from verified OTLP files"
    )
    ttft_sample_count = Column(
        BigInteger, comment="Number of valid model TTFT samples including zero"
    )
    computed_at = Column(
        TIMESTAMP(timezone=True),
        comment="Publication time of the last complete snapshot",
    )
    next_refresh_at = Column(
        TIMESTAMP(timezone=True), comment="Next background refresh deadline"
    )
    source_revision = Column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
        comment="Monotonic source change counter",
    )
    computed_revision = Column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
        comment="Source counter used by the published result",
    )
    complete = Column(
        Boolean,
        nullable=False,
        server_default=text("false"),
        comment="A complete snapshot has been published",
    )
    definition_version = Column(
        Integer,
        nullable=False,
        server_default=text("1"),
        comment="Metric definition revision",
    )
