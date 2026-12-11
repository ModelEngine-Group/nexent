-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

CREATE TABLE IF NOT EXISTS nexent.ag_hosted_runtime_operation_t (
    operation_id VARCHAR(32) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    deployment_id VARCHAR(32) NOT NULL,
    command JSONB NOT NULL,
    status VARCHAR(16) NOT NULL,
    events JSONB NOT NULL DEFAULT '[]',
    error VARCHAR(80),
    terminal_status VARCHAR(16),
    owner VARCHAR(32),
    lease_until TIMESTAMPTZ,
    stopping BOOLEAN NOT NULL DEFAULT FALSE,
    created_by VARCHAR(100), create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100), update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
CREATE INDEX IF NOT EXISTS idx_ag_hosted_runtime_due ON nexent.ag_hosted_runtime_operation_t
    (lease_until, create_time) WHERE status IN ('pending','running');

CREATE TABLE IF NOT EXISTS nexent.ag_hosted_session_t (
    conversation_id INT4 PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    agent_id INT4 NOT NULL,
    version_no INT4 NOT NULL,
    deployment_id VARCHAR(32) NOT NULL,
    context_id VARCHAR(32) NOT NULL,
    pending_message_id VARCHAR(32),
    remote_task_id VARCHAR(256),
    created_by VARCHAR(100), create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100), update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
CREATE INDEX IF NOT EXISTS idx_ag_hosted_session_deployment ON nexent.ag_hosted_session_t
    (tenant_id, deployment_id) WHERE delete_flag = 'N';

COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.operation_id IS 'Idempotent execution operation identity';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.tenant_id IS 'Tenant owning the operation';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.deployment_id IS 'Immutable target deployment identity';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.command IS 'Verified AgentOS command and frozen deployment recipe';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.status IS 'Durable operation progress';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.events IS 'Ordered bounded draft test events';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.error IS 'Sanitized failure category';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.terminal_status IS 'Confirmed test outcome persisted before destructive temporary cleanup';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.owner IS 'Current execution lease owner';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.lease_until IS 'Expiration of the current owner lease';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.stopping IS 'Stop requested by the authorized test owner';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.created_by IS 'User or service creating this record';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.updated_by IS 'User or service updating this record';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.create_time IS 'Time of creation';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.update_time IS 'Time of the most recent write';
COMMENT ON COLUMN nexent.ag_hosted_runtime_operation_t.delete_flag IS 'Logical deletion marker';
COMMENT ON COLUMN nexent.ag_hosted_session_t.conversation_id IS 'Conversation that permanently owns this version binding';
COMMENT ON COLUMN nexent.ag_hosted_session_t.tenant_id IS 'Conversation owner tenant';
COMMENT ON COLUMN nexent.ag_hosted_session_t.agent_id IS 'Published Agent identifier';
COMMENT ON COLUMN nexent.ag_hosted_session_t.version_no IS 'Immutable published version selected for this conversation';
COMMENT ON COLUMN nexent.ag_hosted_session_t.deployment_id IS 'Pinned immutable deployment identity';
COMMENT ON COLUMN nexent.ag_hosted_session_t.context_id IS 'Instance-scoped remote conversation identifier';
COMMENT ON COLUMN nexent.ag_hosted_session_t.pending_message_id IS 'Stable submission identifier until remote quiescence is confirmed';
COMMENT ON COLUMN nexent.ag_hosted_session_t.remote_task_id IS 'Server task identity returned for the pending submission';
COMMENT ON COLUMN nexent.ag_hosted_session_t.created_by IS 'User or service creating this record';
COMMENT ON COLUMN nexent.ag_hosted_session_t.updated_by IS 'User or service updating this record';
COMMENT ON COLUMN nexent.ag_hosted_session_t.create_time IS 'Time of creation';
COMMENT ON COLUMN nexent.ag_hosted_session_t.update_time IS 'Time of the most recent write';
COMMENT ON COLUMN nexent.ag_hosted_session_t.delete_flag IS 'Logical deletion marker';
