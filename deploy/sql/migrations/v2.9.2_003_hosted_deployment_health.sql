-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

CREATE TABLE IF NOT EXISTS nexent.ag_hosted_health_t (
    deployment_id VARCHAR(32) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    agent_id INT4 NOT NULL,
    operation_id VARCHAR(32) NOT NULL,
    state VARCHAR(16) NOT NULL,
    checked_at TIMESTAMPTZ,
    next_check_at TIMESTAMPTZ,
    failures INT4 NOT NULL DEFAULT 0,
    contract VARCHAR(16),
    created_by VARCHAR(100), create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100), update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
CREATE INDEX IF NOT EXISTS idx_ag_hosted_health_due ON nexent.ag_hosted_health_t
    (next_check_at) WHERE delete_flag = 'N' AND next_check_at IS NOT NULL;
COMMENT ON COLUMN nexent.ag_hosted_health_t.deployment_id IS 'Immutable hosted deployment identity';
COMMENT ON COLUMN nexent.ag_hosted_health_t.tenant_id IS 'Tenant that owns the deployment';
COMMENT ON COLUMN nexent.ag_hosted_health_t.agent_id IS 'Agent owning the hosted release';
COMMENT ON COLUMN nexent.ag_hosted_health_t.operation_id IS 'Latest accepted lifecycle command fencing observations';
COMMENT ON COLUMN nexent.ag_hosted_health_t.state IS 'Most recently observed service readiness';
COMMENT ON COLUMN nexent.ag_hosted_health_t.checked_at IS 'Time of most recent completed observation';
COMMENT ON COLUMN nexent.ag_hosted_health_t.next_check_at IS 'Time of the next bounded health probe';
COMMENT ON COLUMN nexent.ag_hosted_health_t.failures IS 'Consecutive failures since successful probe or explicit start';
COMMENT ON COLUMN nexent.ag_hosted_health_t.contract IS 'Hosted contract version confirmed on the running instance';
COMMENT ON COLUMN nexent.ag_hosted_health_t.created_by IS 'Actor creating the observation';
COMMENT ON COLUMN nexent.ag_hosted_health_t.updated_by IS 'Actor updating the observation';
COMMENT ON COLUMN nexent.ag_hosted_health_t.create_time IS 'Time of creation';
COMMENT ON COLUMN nexent.ag_hosted_health_t.update_time IS 'Time of last write';
COMMENT ON COLUMN nexent.ag_hosted_health_t.delete_flag IS 'Logical deletion marker';
