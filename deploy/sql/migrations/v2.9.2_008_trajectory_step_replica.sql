-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- A receipt survives source deletion so an interrupted remote removal can be retried.
CREATE TABLE IF NOT EXISTS nexent.trajectory_step_replica_t (
    replica_id UUID PRIMARY KEY,
    target_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(100) NOT NULL,
    trajectory_id UUID NOT NULL,
    source_indexed_at TIMESTAMPTZ NOT NULL,
    confirmed_at TIMESTAMPTZ,
    lease_token UUID,
    retry_at TIMESTAMPTZ,
    created_by VARCHAR(100),
    create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) DEFAULT 'N'
);

COMMENT ON TABLE nexent.trajectory_step_replica_t IS 'Delivery and removal receipts for optional external step indexes';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.replica_id IS 'Immutable identifier for a destination, tenant, execution and step publication';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.target_id IS 'Digest identifying the provider and its physical index generation';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.tenant_id IS 'Tenant that owns this external copy, retained for scoped deletion';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.trajectory_id IS 'Source execution, retained after local expiry or compaction';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.source_indexed_at IS 'Exact committed timestamp of the local step revision';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.confirmed_at IS 'Search visibility acknowledged by the provider, null while pending';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.lease_token IS 'Token for rejecting a stale worker acknowledgement';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.retry_at IS 'Earliest reclaim time for an interrupted operation';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.created_by IS 'Ops worker creating the delivery receipt';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.create_time IS 'Time the external publication was reserved';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.updated_by IS 'Ops worker updating the receipt';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.update_time IS 'Last delivery state change';
COMMENT ON COLUMN nexent.trajectory_step_replica_t.delete_flag IS 'Logical deletion flag, N for active rows';

CREATE INDEX IF NOT EXISTS idx_trajectory_replica_source
    ON nexent.trajectory_step_replica_t (target_id, tenant_id, trajectory_id, source_indexed_at);
