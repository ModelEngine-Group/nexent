-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
-- Return the super administrator to a platform-scoped, tenant-less membership.
--
-- Binding the SU to a business tenant made every tenant-delete cascade select
-- its membership and disable the account. An empty tenant_id keeps the SU out
-- of every tenant-scoped statement; scoped reads still resolve to a real tenant
-- through resolve_tenant_id_from_user_tenant_record, which falls back to the
-- first active tenant instead of the literal DEFAULT_TENANT_ID sentinel.
--
-- (user_id, tenant_id) is unique and covers soft-deleted rows, so a historical
-- tenant-less row must be revived rather than collided with by an in-place
-- UPDATE. Numbered above the v2.9.0 bundle because that bundle's placeholder
-- reconciliation moves empty memberships back onto a real tenant.
--
-- Idempotent: once every special identity holds an active tenant-less row and
-- no active business-tenant row, all three statements match nothing.

BEGIN;

-- 1. Revive a retired tenant-less membership for a special identity that is
--    still bound to a business tenant.
UPDATE nexent.user_tenant_t AS tenantless
SET delete_flag = 'N',
    updated_by = 'su-tenantless-migration',
    update_time = CURRENT_TIMESTAMP
WHERE tenantless.tenant_id = ''
  AND tenantless.delete_flag = 'Y'
  AND EXISTS (
      SELECT 1 FROM nexent.user_account_t AS account
      WHERE account.user_id = tenantless.user_id
        AND account.delete_flag = 'N'
        AND account.user_roles && ARRAY['SU', 'ASSET_OWNER']::VARCHAR(30)[]
  )
  AND EXISTS (
      SELECT 1 FROM nexent.user_tenant_t AS bound
      WHERE bound.user_id = tenantless.user_id
        AND bound.delete_flag = 'N'
        AND bound.tenant_id <> ''
  );

-- 2. Retire the business-tenant memberships now covered by a tenant-less row.
UPDATE nexent.user_tenant_t AS bound
SET delete_flag = 'Y',
    updated_by = 'su-tenantless-migration',
    update_time = CURRENT_TIMESTAMP
WHERE bound.delete_flag = 'N'
  AND bound.tenant_id <> ''
  AND EXISTS (
      SELECT 1 FROM nexent.user_account_t AS account
      WHERE account.user_id = bound.user_id
        AND account.delete_flag = 'N'
        AND account.user_roles && ARRAY['SU', 'ASSET_OWNER']::VARCHAR(30)[]
  )
  AND EXISTS (
      SELECT 1 FROM nexent.user_tenant_t AS tenantless
      WHERE tenantless.user_id = bound.user_id
        AND tenantless.tenant_id = ''
        AND tenantless.delete_flag = 'N'
  );

-- 3. Special identities that never had a tenant-less row: clear in place.
UPDATE nexent.user_tenant_t AS bound
SET tenant_id = '',
    updated_by = 'su-tenantless-migration',
    update_time = CURRENT_TIMESTAMP
WHERE bound.delete_flag = 'N'
  AND bound.tenant_id <> ''
  AND EXISTS (
      SELECT 1 FROM nexent.user_account_t AS account
      WHERE account.user_id = bound.user_id
        AND account.delete_flag = 'N'
        AND account.user_roles && ARRAY['SU', 'ASSET_OWNER']::VARCHAR(30)[]
  )
  AND NOT EXISTS (
      SELECT 1 FROM nexent.user_tenant_t AS tenantless
      WHERE tenantless.user_id = bound.user_id
        AND tenantless.tenant_id = ''
  );

COMMIT;