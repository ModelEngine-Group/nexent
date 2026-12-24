-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- The memory resource gained the full_scope point after the built-in role
-- seeds were written. Backfill it for ADMIN so the administrator keeps
-- whole-catalog access. ASSET_OWNER intentionally only holds view/edit on
-- tenant memory; granting full_scope without create/delete would advertise
-- a select-all state the role does not actually have.
-- Idempotent: the NOT EXISTS guard makes re-runs a no-op.

BEGIN;

INSERT INTO nexent.role_permission_t (user_role, permission_category, permission_type, permission_subtype, tenant_id)
SELECT seed.user_role, 'RESOURCE', 'mem.tenant', 'full_scope', ''
FROM (VALUES ('ADMIN')) AS seed(user_role)
WHERE NOT EXISTS (
    SELECT 1 FROM nexent.role_permission_t existing
    WHERE existing.user_role = seed.user_role
      AND existing.permission_category = 'RESOURCE'
      AND existing.permission_type = 'mem.tenant'
      AND existing.permission_subtype = 'full_scope'
      AND existing.tenant_id = ''
);

COMMIT;