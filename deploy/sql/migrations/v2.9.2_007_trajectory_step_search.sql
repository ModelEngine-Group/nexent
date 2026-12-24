-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.trajectory_execution_t
    ADD COLUMN IF NOT EXISTS execution_status VARCHAR(30),
    ADD COLUMN IF NOT EXISTS capture_status VARCHAR(30),
    ADD COLUMN IF NOT EXISTS step_index_state VARCHAR(20),
    ADD COLUMN IF NOT EXISTS publication_no BIGINT,
    ADD COLUMN IF NOT EXISTS confirmed_sha256 VARCHAR(64),
    ADD COLUMN IF NOT EXISTS index_version INT4,
    ADD COLUMN IF NOT EXISTS indexed_at TIMESTAMPTZ;

COMMENT ON COLUMN nexent.trajectory_execution_t.execution_status IS 'Original execution outcome, independent of archive availability';
COMMENT ON COLUMN nexent.trajectory_execution_t.capture_status IS 'Verified archive availability, including incomplete, corrupt and expired';
COMMENT ON COLUMN nexent.trajectory_execution_t.step_index_state IS 'Projection state: pending, ready, failed, revoking or excluded';
COMMENT ON COLUMN nexent.trajectory_execution_t.publication_no IS 'Published execution revision within its conversation manifest';
COMMENT ON COLUMN nexent.trajectory_execution_t.confirmed_sha256 IS 'Checksum of the confirmed OTLP archive prefix';
COMMENT ON COLUMN nexent.trajectory_execution_t.index_version IS 'Schema and extraction version of the last committed step projection';
COMMENT ON COLUMN nexent.trajectory_execution_t.indexed_at IS 'Completion time of the last committed step projection';

CREATE TABLE IF NOT EXISTS nexent.trajectory_step_t (
    step_id UUID PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    trajectory_id UUID NOT NULL,
    node_id VARCHAR(512) NOT NULL,
    trace_id VARCHAR(64) NOT NULL,
    span_id VARCHAR(64) NOT NULL,
    parent_node_id VARCHAR(512),
    step_order INT4 NOT NULL,
    agent_id INT4,
    agent_version_no INT4,
    node_kind VARCHAR(20) NOT NULL,
    tool_name VARCHAR(256),
    skill_id VARCHAR(128),
    call_id VARCHAR(128),
    request_id VARCHAR(128),
    step_status VARCHAR(30) NOT NULL,
    error_code VARCHAR(64),
    dispatched BOOLEAN NOT NULL,
    recovered_by VARCHAR(512),
    same_target BOOLEAN,
    parameters_changed BOOLEAN,
    result_changed BOOLEAN,
    evidence_complete BOOLEAN NOT NULL,
    started_at TIMESTAMPTZ,
    duration_ms DOUBLE PRECISION,
    created_by VARCHAR(100),
    create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) DEFAULT 'N'
);

COMMENT ON TABLE nexent.trajectory_step_t IS 'Rebuildable operation metadata for authorized trajectory searches';
COMMENT ON COLUMN nexent.trajectory_step_t.step_id IS 'Technical identifier of the derived step row';
COMMENT ON COLUMN nexent.trajectory_step_t.tenant_id IS 'Tenant that owned the archive at indexing time';
COMMENT ON COLUMN nexent.trajectory_step_t.trajectory_id IS 'Execution containing the original business node';
COMMENT ON COLUMN nexent.trajectory_step_t.node_id IS 'Unfolded node identity within the execution';
COMMENT ON COLUMN nexent.trajectory_step_t.trace_id IS 'Original trace identifier for evidence verification';
COMMENT ON COLUMN nexent.trajectory_step_t.span_id IS 'Original span identifier for evidence verification';
COMMENT ON COLUMN nexent.trajectory_step_t.parent_node_id IS 'Original parent node when available';
COMMENT ON COLUMN nexent.trajectory_step_t.step_order IS 'Zero-based order in the parsed execution';
COMMENT ON COLUMN nexent.trajectory_step_t.agent_id IS 'Actual owning Agent, including a child Agent';
COMMENT ON COLUMN nexent.trajectory_step_t.agent_version_no IS 'Captured version, zero for draft and null if unknown';
COMMENT ON COLUMN nexent.trajectory_step_t.node_kind IS 'Agent, model, tool or rejection phase';
COMMENT ON COLUMN nexent.trajectory_step_t.tool_name IS 'Tool identifier on a dispatched call or rejection';
COMMENT ON COLUMN nexent.trajectory_step_t.skill_id IS 'Bound skill identifier when available';
COMMENT ON COLUMN nexent.trajectory_step_t.call_id IS 'Local tool invocation identifier';
COMMENT ON COLUMN nexent.trajectory_step_t.request_id IS 'Related model request identifier';
COMMENT ON COLUMN nexent.trajectory_step_t.step_status IS 'Normalized business result of this operation';
COMMENT ON COLUMN nexent.trajectory_step_t.error_code IS 'Allowlisted diagnostic category without the original error message';
COMMENT ON COLUMN nexent.trajectory_step_t.dispatched IS 'Whether a business tool was actually invoked';
COMMENT ON COLUMN nexent.trajectory_step_t.recovered_by IS 'Node that later recovered this failure in the same execution';
COMMENT ON COLUMN nexent.trajectory_step_t.same_target IS 'Same known target as the previous attempt, null when unknown';
COMMENT ON COLUMN nexent.trajectory_step_t.parameters_changed IS 'Whether complete invocation arguments changed, null when unknown';
COMMENT ON COLUMN nexent.trajectory_step_t.result_changed IS 'Whether complete tool results changed, null when unknown';
COMMENT ON COLUMN nexent.trajectory_step_t.evidence_complete IS 'Complete execution coverage without known gaps for this node';
COMMENT ON COLUMN nexent.trajectory_step_t.started_at IS 'Recorded start time of the source step';
COMMENT ON COLUMN nexent.trajectory_step_t.duration_ms IS 'Recorded step duration in milliseconds';
COMMENT ON COLUMN nexent.trajectory_step_t.created_by IS 'Projection writer';
COMMENT ON COLUMN nexent.trajectory_step_t.create_time IS 'Row creation time';
COMMENT ON COLUMN nexent.trajectory_step_t.updated_by IS 'Last projection writer';
COMMENT ON COLUMN nexent.trajectory_step_t.update_time IS 'Last update time';
COMMENT ON COLUMN nexent.trajectory_step_t.delete_flag IS 'Logical deletion flag, N for active rows';

CREATE INDEX IF NOT EXISTS idx_trajectory_step_order
    ON nexent.trajectory_step_t (tenant_id, trajectory_id, step_order, node_id)
    WHERE delete_flag = 'N';
CREATE INDEX IF NOT EXISTS idx_trajectory_step_agent_tool
    ON nexent.trajectory_step_t (tenant_id, agent_id, agent_version_no, tool_name, started_at DESC, trajectory_id)
    WHERE delete_flag = 'N';
CREATE INDEX IF NOT EXISTS idx_trajectory_step_tool
    ON nexent.trajectory_step_t (tenant_id, tool_name, started_at DESC, trajectory_id)
    WHERE delete_flag = 'N';
