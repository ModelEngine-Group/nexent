-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.ops_compaction_outbox_t
    ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS quarantined_at TIMESTAMPTZ;

COMMENT ON COLUMN nexent.ops_compaction_outbox_t.attempt_count IS 'Delivery failures since the record was queued or released for replay';
COMMENT ON COLUMN nexent.ops_compaction_outbox_t.next_attempt_at IS 'First time the worker may attempt to deliver this record';
COMMENT ON COLUMN nexent.ops_compaction_outbox_t.quarantined_at IS 'Time automatic delivery stopped until an operator releases the record';

CREATE INDEX IF NOT EXISTS idx_ops_compaction_outbox_due
    ON nexent.ops_compaction_outbox_t (next_attempt_at, queued_at, tenant_id, run_id)
    WHERE quarantined_at IS NULL;
