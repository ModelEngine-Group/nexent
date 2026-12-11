-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.ag_tenant_agent_t
    ADD COLUMN IF NOT EXISTS execution_mode VARCHAR(30) NOT NULL DEFAULT 'native',
    ADD COLUMN IF NOT EXISTS hosted_binding JSONB;

COMMENT ON COLUMN nexent.ag_tenant_agent_t.execution_mode IS 'Execution mode for native and hosted agents';
COMMENT ON COLUMN nexent.ag_tenant_agent_t.hosted_binding IS 'Private hosted draft or published deployment binding';

CREATE TABLE IF NOT EXISTS nexent.ag_hosted_image_t (
    artifact_id VARCHAR(32) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    agent_id INTEGER NOT NULL,
    filename VARCHAR(255) NOT NULL,
    size_bytes BIGINT NOT NULL,
    status VARCHAR(30) NOT NULL,
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    writer_id VARCHAR(32),
    archive_sha256 VARCHAR(64),
    image_id VARCHAR(71),
    architecture VARCHAR(30),
    declared_contract_version VARCHAR(30),
    error VARCHAR(100),
    create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);

COMMENT ON COLUMN nexent.ag_hosted_image_t.artifact_id IS 'Opaque upload reservation and sealed artifact identifier';
COMMENT ON COLUMN nexent.ag_hosted_image_t.tenant_id IS 'Tenant owning this private archive';
COMMENT ON COLUMN nexent.ag_hosted_image_t.agent_id IS 'Draft owning the upload reservation';
COMMENT ON COLUMN nexent.ag_hosted_image_t.filename IS 'Display-only client filename';
COMMENT ON COLUMN nexent.ag_hosted_image_t.size_bytes IS 'Reserved and verified raw archive byte length';
COMMENT ON COLUMN nexent.ag_hosted_image_t.status IS 'Upload and verification state';
COMMENT ON COLUMN nexent.ag_hosted_image_t.expires_at IS 'UTC expiration of an unfinished upload';
COMMENT ON COLUMN nexent.ag_hosted_image_t.writer_id IS 'Fencing token for the current upload attempt';
COMMENT ON COLUMN nexent.ag_hosted_image_t.archive_sha256 IS 'Digest of the sealed raw archive bytes';
COMMENT ON COLUMN nexent.ag_hosted_image_t.image_id IS 'Docker image configuration digest';
COMMENT ON COLUMN nexent.ag_hosted_image_t.architecture IS 'Verified Linux target architecture';
COMMENT ON COLUMN nexent.ag_hosted_image_t.declared_contract_version IS 'Hosted protocol version declared in image labels';
COMMENT ON COLUMN nexent.ag_hosted_image_t.error IS 'Sanitized upload or validation failure category';
COMMENT ON COLUMN nexent.ag_hosted_image_t.create_time IS 'Creation time';
COMMENT ON COLUMN nexent.ag_hosted_image_t.update_time IS 'Update time';
COMMENT ON COLUMN nexent.ag_hosted_image_t.created_by IS 'Creator';
COMMENT ON COLUMN nexent.ag_hosted_image_t.updated_by IS 'Updater';
COMMENT ON COLUMN nexent.ag_hosted_image_t.delete_flag IS 'Whether it is deleted. Optional values: Y/N';

CREATE TABLE IF NOT EXISTS nexent.ag_hosted_operation_t (
    operation_id VARCHAR(32) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    agent_id INTEGER NOT NULL,
    idempotency_key VARCHAR(128) NOT NULL,
    request_digest VARCHAR(64) NOT NULL,
    action VARCHAR(30) NOT NULL,
    status VARCHAR(30) NOT NULL,
    expected_revision INTEGER NOT NULL,
    expected_version INTEGER NOT NULL,
    version_no INTEGER,
    operation_config JSONB NOT NULL,
    error VARCHAR(100),
    retry_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    attempt_id VARCHAR(32),
    create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);

COMMENT ON COLUMN nexent.ag_hosted_operation_t.operation_id IS 'Stable deployment command and receipt identifier';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.tenant_id IS 'Owning tenant';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.agent_id IS 'Target agent identifier';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.idempotency_key IS 'Caller-provided submission key scoped to this agent and user';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.request_digest IS 'Hash of the normalized request';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.action IS 'Deployment, release, or test action';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.status IS 'Durable action status';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.expected_revision IS 'Draft revision when the operation was accepted';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.expected_version IS 'Current publication when the operation was accepted';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.version_no IS 'Result or target version';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.operation_config IS 'Frozen executable configuration and user-requested action parameters';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.error IS 'Sanitized operation failure category';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.retry_at IS 'UTC time when reconciliation is next due';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.attempt_id IS 'Fencing token of the active reconciler';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.create_time IS 'Creation time';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.update_time IS 'Update time';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.created_by IS 'Creator';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.updated_by IS 'Updater';
COMMENT ON COLUMN nexent.ag_hosted_operation_t.delete_flag IS 'Whether it is deleted. Optional values: Y/N';

CREATE INDEX IF NOT EXISTS idx_hosted_image_tenant ON nexent.ag_hosted_image_t
    (tenant_id, status, expires_at) WHERE delete_flag = 'N';
CREATE INDEX IF NOT EXISTS idx_hosted_operation_due ON nexent.ag_hosted_operation_t
    (retry_at, status) WHERE delete_flag = 'N' AND status IN ('pending', 'running', 'cleaning');
CREATE INDEX IF NOT EXISTS idx_hosted_operation_agent ON nexent.ag_hosted_operation_t
    (tenant_id, agent_id, created_by, idempotency_key) WHERE delete_flag = 'N';
