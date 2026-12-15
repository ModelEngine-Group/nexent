-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Multi-level user groups: parent and ancestor-path columns, path backfill and
-- repair, partial indexes for the hierarchy and membership lookups, and the
-- MAX_GROUP_MEMBERS seed. Every statement is safe to run again.

-- 1. Hierarchy columns; existence and sibling uniqueness are checked by the service.
ALTER TABLE nexent.tenant_group_info_t
    ADD COLUMN IF NOT EXISTS parent_group_id INTEGER;

ALTER TABLE nexent.tenant_group_info_t
    ADD COLUMN IF NOT EXISTS group_path VARCHAR(128);

COMMENT ON COLUMN nexent.tenant_group_info_t.parent_group_id
    IS 'Parent group ID, NULL for top-level groups; logical reference checked by the group service';

COMMENT ON COLUMN nexent.tenant_group_info_t.group_path
    IS 'Ancestor group ID path from the tenant root to this group, e.g. /1/5/12/; used to find a whole subtree';

-- 2. Pre-hierarchy groups were all top-level: backfill only rows without a path.
UPDATE nexent.tenant_group_info_t
SET group_path = '/' || group_id::text || '/',
    parent_group_id = NULL
WHERE group_path IS NULL;

-- 3. Top-level rows still without a path (including soft-deleted ones) get their own ID path.
UPDATE nexent.tenant_group_info_t
SET group_path = '/' || group_id::text || '/'
WHERE group_path IS NULL
  AND parent_group_id IS NULL;

-- 4. Rebuild active paths from the parent chain: children skipped a path-less
-- default group's ID; deleted rows are walked as parents but never rewritten.
WITH RECURSIVE chain AS (
    SELECT group_id,
           group_id AS target_id,
           '/' || group_id::text || '/' AS canonical_path
    FROM nexent.tenant_group_info_t
    WHERE parent_group_id IS NULL

    UNION ALL

    SELECT child.group_id,
           child.group_id,
           chain.canonical_path || child.group_id::text || '/'
    FROM nexent.tenant_group_info_t AS child
    JOIN chain ON child.parent_group_id = chain.group_id
)
UPDATE nexent.tenant_group_info_t AS target
SET group_path = chain.canonical_path
FROM chain
WHERE target.group_id = chain.target_id
  AND target.delete_flag = 'N'
  AND target.group_path IS DISTINCT FROM chain.canonical_path;

-- 5. Partial indexes: every group read filters delete_flag = 'N'.
CREATE INDEX IF NOT EXISTS idx_tenant_group_info_tenant_active
    ON nexent.tenant_group_info_t (tenant_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_info_parent_active
    ON nexent.tenant_group_info_t (parent_group_id)
    WHERE delete_flag = 'N';

-- varchar_pattern_ops so subtree lookups by LIKE 'prefix%' can use the index.
CREATE INDEX IF NOT EXISTS idx_tenant_group_info_path_active
    ON nexent.tenant_group_info_t (group_path varchar_pattern_ops)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_user_group_active
    ON nexent.tenant_group_user_t (group_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_user_user_active
    ON nexent.tenant_group_user_t (user_id)
    WHERE delete_flag = 'N';

-- 6. Seed the member limit under the shared configuration writer lock; an
-- existing active row (a value saved on the page) is kept.
BEGIN;

SELECT pg_advisory_xact_lock(hashtext('nexent_system_configuration'));

INSERT INTO nexent.sys_configuration_t (
    configuration_key,
    configuration_value,
    created_by,
    updated_by,
    delete_flag
)
SELECT seed.configuration_key, seed.configuration_value, 'system', 'system', 'N'
FROM (
    VALUES
    ('MAX_GROUP_MEMBERS', '1000'::jsonb)
) AS seed(configuration_key, configuration_value)
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.sys_configuration_t AS existing
    WHERE existing.configuration_key = seed.configuration_key
      AND existing.delete_flag = 'N'
);

COMMIT;