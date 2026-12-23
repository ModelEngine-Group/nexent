-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Cover models registered after migration 021 and before model grant writes were enabled.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM nexent.schema_migrations
        WHERE migration_id = 'v2.9.1_023_model_grant_backfill.sql'
    ) THEN
        RETURN;
    END IF;

    INSERT INTO nexent.resource_grant_t
        (tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by)
    SELECT COALESCE(model.tenant_id, ''), 'model', model.model_id::text, 'all', NULL, 'use',
        model.created_by, model.updated_by
    FROM nexent.model_record_t AS model
    WHERE model.delete_flag = 'N'
      -- A missing row for a model covered by the first migration can be an
      -- intentional revocation. Only backfill models created in the rollout gap.
      AND model.create_time > (
          SELECT executed_at FROM nexent.schema_migrations
          WHERE migration_id = 'v2.9.0_021_permission_evolution.sql'
      )
      AND NOT EXISTS (
        SELECT 1 FROM nexent.resource_grant_t AS grant_record
        WHERE grant_record.tenant_id = COALESCE(model.tenant_id, '')
          AND grant_record.resource_type = 'model'
          AND grant_record.resource_id = model.model_id::text
      );
END $$;
