-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

CREATE TABLE IF NOT EXISTS nexent.ops_compaction_outbox_t (
    tenant_id VARCHAR(100) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    payload JSONB NOT NULL,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, run_id)
);
COMMENT ON TABLE nexent.ops_compaction_outbox_t IS 'Confirmed chat compaction facts awaiting durable transfer to Ops';
COMMENT ON COLUMN nexent.ops_compaction_outbox_t.payload IS 'Structured monitoring fact without message content or user identity';
CREATE INDEX IF NOT EXISTS idx_ops_compaction_outbox_ready
    ON nexent.ops_compaction_outbox_t (queued_at, tenant_id, run_id);
