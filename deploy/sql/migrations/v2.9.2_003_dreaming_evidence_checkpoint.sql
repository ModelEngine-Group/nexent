-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.memory_dreaming_audit_t
    ADD COLUMN IF NOT EXISTS evidence_through timestamp without time zone;

COMMENT ON COLUMN nexent.memory_dreaming_audit_t.evidence_through IS
    'Exclusive input boundary of a completed Dreaming run. Pending evidence is recorded in its decisions.';
