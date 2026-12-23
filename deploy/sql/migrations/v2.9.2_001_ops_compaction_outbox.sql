-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

CREATE TABLE IF NOT EXISTS nexent.ops_compaction_outbox_t (
    id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    run_id VARCHAR(128) NOT NULL,
    payload JSONB NOT NULL,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_ops_compaction_outbox_tenant_run UNIQUE (tenant_id, run_id)
);

-- Upgrade databases initialized by an earlier pre-merge build.
DO $migration$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'nexent.ops_compaction_outbox_t'::regclass
          AND conname = 'uq_ops_compaction_outbox_tenant_run'
    ) THEN
        ALTER TABLE nexent.ops_compaction_outbox_t
            ADD COLUMN id SERIAL,
            DROP CONSTRAINT ops_compaction_outbox_t_pkey,
            ADD PRIMARY KEY (id),
            ADD CONSTRAINT uq_ops_compaction_outbox_tenant_run UNIQUE (tenant_id, run_id);
    END IF;
END;
$migration$;

COMMENT ON COLUMN nexent.ops_compaction_outbox_t.id IS 'Generated identifier for the queued record';

COMMENT ON TABLE nexent.ops_compaction_outbox_t IS 'Confirmed chat compaction facts awaiting durable transfer to Ops';
COMMENT ON COLUMN nexent.ops_compaction_outbox_t.payload IS 'Structured monitoring fact without message content or user identity';
CREATE INDEX IF NOT EXISTS idx_ops_compaction_outbox_ready
    ON nexent.ops_compaction_outbox_t (queued_at, tenant_id, run_id);
