-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Ops verifies the archived source receipt before populating these nullable references.
ALTER TABLE nexent.trajectory_execution_t
    ADD COLUMN IF NOT EXISTS legacy_tenant_id VARCHAR(100),
    ADD COLUMN IF NOT EXISTS legacy_user_message_id INT4,
    ADD COLUMN IF NOT EXISTS legacy_assistant_message_id INT4;

COMMENT ON COLUMN nexent.trajectory_execution_t.legacy_tenant_id IS
    'Tenant of the verified historical archive receipt';
COMMENT ON COLUMN nexent.trajectory_execution_t.legacy_user_message_id IS
    'Original user message from a unique historical capture';
COMMENT ON COLUMN nexent.trajectory_execution_t.legacy_assistant_message_id IS
    'Sole matching legacy reply for read-only display';
