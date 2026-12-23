-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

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
