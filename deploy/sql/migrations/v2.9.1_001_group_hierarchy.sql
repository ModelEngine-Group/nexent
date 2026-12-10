-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- The previous release's merged migration can create another default group.
ALTER TABLE nexent.tenant_group_info_t
    ADD COLUMN IF NOT EXISTS parent_group_id INTEGER,
    ADD COLUMN IF NOT EXISTS group_path VARCHAR(128);

COMMENT ON COLUMN nexent.tenant_group_info_t.parent_group_id IS
    'Immediate parent group ID, or NULL for a top-level group.';
COMMENT ON COLUMN nexent.tenant_group_info_t.group_path IS
    'Slash-delimited ancestor and current group IDs, for example /1/5/12/.';

-- Existing groups are roots. Leave populated hierarchy paths intact.
UPDATE nexent.tenant_group_info_t
SET group_path = '/' || group_id || '/'
WHERE group_path IS NULL AND parent_group_id IS NULL;
