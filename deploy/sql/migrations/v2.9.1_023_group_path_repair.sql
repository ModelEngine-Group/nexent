-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Repair group_path for groups created below a default group that has no path.
--
-- group_path is the chain of group IDs from the tenant root down to a group,
-- and every subtree operation (move, batch delete) selects its rows by that
-- path prefix. The hierarchy migration gave each group that existed at that
-- time a path, but tenants created afterwards received their default group
-- without one. While that group had no path, the application used "/" for
-- its children, so the children received paths that skip the default group's
-- ID (for example "/12/" instead of "/7/12/"), and deeper groups were built
-- on top of those. A subtree query by the default group's path then found
-- none of them.
--
-- parent_group_id was always written correctly, so the path of every group
-- can be rebuilt from it. The statements are safe to run again: they only
-- write rows whose stored path differs from the rebuilt one.

BEGIN;

-- 1. Top-level groups without a path receive the path built from their own
--    ID, the same one the hierarchy migration gave every group it found.
--    Soft-deleted rows are included as well, exactly as there, so that no
--    top-level row is left without a path.
UPDATE nexent.tenant_group_info_t
SET group_path = '/' || group_id::text || '/'
WHERE group_path IS NULL
  AND parent_group_id IS NULL;

-- 2. Rebuild the path of every active group from its parent chain.
--
--    The recursive query walks the hierarchy from the top level downwards and
--    carries the rebuilt path of the parent into each child, so a grandchild
--    is derived from its child's rebuilt path rather than from the wrong path
--    still stored for that child. One statement therefore settles any depth,
--    in the order the levels depend on each other.
--
--    The walk reads soft-deleted rows as parents so that an active group left
--    below a deleted default group is reached as well, but only active rows
--    are written: a deleted row keeps the path it had while it was in use.
--    A group whose parent row no longer exists is not reachable from the top
--    level and is left alone.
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

COMMIT;
