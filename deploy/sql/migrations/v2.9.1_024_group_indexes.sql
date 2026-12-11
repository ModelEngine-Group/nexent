-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Indexes for the lookups of the group hierarchy and of group memberships.
-- Every read filters the soft-delete flag, so each index is partial and holds
-- active rows only; a partial index can only serve a query that states the
-- same predicate, which every group query does.
--
-- tenant_group_info_t:
--   tenant_id   - the tree, the paginated list and the tenant group quota
--                 all select the active groups of one tenant
--   parent_group_id - the tree is assembled by parent, and the single delete
--                 counts the active children of a group
--   group_path  - moves and cascade deletes collect a subtree by the prefix
--                 of its path. LIKE 'prefix%' only uses an index that is
--                 built with a pattern operator class.
--
-- tenant_group_user_t:
--   group_id    - the direct member count shown in the tree and the member
--                 limit check
--   user_id     - the groups of a user, read for lists and authorization
--
-- The statements are safe to run again.

CREATE INDEX IF NOT EXISTS idx_tenant_group_info_tenant_active
    ON nexent.tenant_group_info_t (tenant_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_info_parent_active
    ON nexent.tenant_group_info_t (parent_group_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_info_path_active
    ON nexent.tenant_group_info_t (group_path varchar_pattern_ops)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_user_group_active
    ON nexent.tenant_group_user_t (group_id)
    WHERE delete_flag = 'N';

CREATE INDEX IF NOT EXISTS idx_tenant_group_user_user_active
    ON nexent.tenant_group_user_t (user_id)
    WHERE delete_flag = 'N';
