-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

BEGIN;

CREATE TABLE IF NOT EXISTS nexent.diagnosis_history_t (
    history_id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    summary JSONB NOT NULL,
    snapshot JSONB NOT NULL,
    created_by VARCHAR(100) NOT NULL,
    create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    delete_flag VARCHAR(1) DEFAULT 'N' NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_diagnosis_history_owner
    ON nexent.diagnosis_history_t (tenant_id, created_by, history_id);

COMMENT ON TABLE nexent.diagnosis_history_t IS 'Private on-demand diagnosis reports';
COMMENT ON COLUMN nexent.diagnosis_history_t.history_id IS 'One explicitly submitted diagnosis';
COMMENT ON COLUMN nexent.diagnosis_history_t.tenant_id IS 'Tenant at submission';
COMMENT ON COLUMN nexent.diagnosis_history_t.summary IS 'Counts only, for the private history list';
COMMENT ON COLUMN nexent.diagnosis_history_t.snapshot IS 'Request and report, without archive bodies';

COMMIT;
