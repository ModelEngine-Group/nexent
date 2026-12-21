-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.memory_dreaming_audit_t
    ADD COLUMN IF NOT EXISTS available_at timestamp,
    ADD COLUMN IF NOT EXISTS retry_count integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS draft jsonb;

CREATE TABLE IF NOT EXISTS nexent.memory_long_term_draft_t (
    tenant_id varchar(100) NOT NULL,
    scope varchar(10) NOT NULL CHECK (scope IN ('tenant', 'user')),
    subject_id varchar(100) NOT NULL,
    content text NOT NULL,
    revision varchar(32) NOT NULL,
    parent_version_id bigint,
    PRIMARY KEY (tenant_id, scope, subject_id)
);

CREATE TABLE IF NOT EXISTS nexent.memory_dreaming_draft_batch_t (
    run_id bigint NOT NULL REFERENCES nexent.memory_dreaming_audit_t(run_id) ON DELETE CASCADE,
    stage integer NOT NULL,
    position integer NOT NULL,
    content text NOT NULL,
    evidence_ids bigint[] NOT NULL,
    PRIMARY KEY (run_id, stage, position)
);
