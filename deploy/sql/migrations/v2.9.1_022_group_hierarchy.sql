-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Multi-level user groups. Every group stores its direct parent and the full
-- path of ancestor group IDs from the tenant root down to itself. The group
-- service maintains both columns and checks parent existence, tenant ownership
-- and sibling name uniqueness; there is no database foreign key.
ALTER TABLE nexent.tenant_group_info_t
    ADD COLUMN IF NOT EXISTS parent_group_id INTEGER;

ALTER TABLE nexent.tenant_group_info_t
    ADD COLUMN IF NOT EXISTS group_path VARCHAR(128);

COMMENT ON COLUMN nexent.tenant_group_info_t.parent_group_id
    IS 'Parent group ID, NULL for top-level groups; logical reference checked by the group service';

COMMENT ON COLUMN nexent.tenant_group_info_t.group_path
    IS 'Ancestor group ID path from the tenant root to this group, e.g. /1/5/12/; used to find a whole subtree';

-- Groups that existed before the hierarchy were all top-level. Give them a
-- canonical path built from their own ID so subtree queries treat them as
-- roots. Only rows without a path are touched, so re-running this file leaves
-- paths written by the application unchanged.
UPDATE nexent.tenant_group_info_t
SET group_path = '/' || group_id::text || '/',
    parent_group_id = NULL
WHERE group_path IS NULL;
