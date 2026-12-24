-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- v2.9.1_023_permission_evolution.sql creates the table and migrates legacy groups.
CREATE INDEX IF NOT EXISTS idx_resource_grant_resource
    ON nexent.resource_grant_t (tenant_id, resource_type, resource_id);
CREATE INDEX IF NOT EXISTS idx_resource_grant_group
    ON nexent.resource_grant_t (tenant_id, group_id);

DO $resource_grants$
BEGIN
    -- Preserve the original owner when legacy grants have no creator.
    WITH owners AS (
        SELECT tenant_id, 'mcp' AS resource_type, mcp_id::text AS resource_id, user_id AS owner_id
        FROM nexent.mcp_record_t
        WHERE delete_flag = 'N' AND COALESCE(created_by, '') = ''
        UNION ALL
        SELECT tenant_id, 'aidp_kb', kb_id, owner_user_id
        FROM nexent.aidp_kb_permission_t
        WHERE delete_flag = 'N' AND COALESCE(created_by, '') = ''
    )
    UPDATE nexent.resource_grant_t AS g
    SET created_by = owners.owner_id, updated_by = owners.owner_id
    FROM owners
    WHERE g.tenant_id = owners.tenant_id AND g.resource_type = owners.resource_type
      AND g.resource_id = owners.resource_id AND g.delete_flag = 'N'
      AND g.created_by = '' AND g.updated_by = '' AND owners.owner_id <> '';

    -- Remember earlier deployments of the split migrations. A missing grant
    -- after the tenant-aware rollout can be an intentional revocation.
    IF NOT EXISTS (
        SELECT 1 FROM nexent.schema_migrations
        WHERE migration_id IN ('v2.9.2_003_model_grant_tenant_cleanup.sql',
                               'v2.9.2_007_resource_grant_migration.sql')
    ) THEN
        -- Transfer only defaults that predate tenant-aware grants. The base
        -- migration can also recreate empty-tenant defaults during a replay.
        UPDATE nexent.resource_grant_t AS legacy
        SET tenant_id = model.tenant_id
        FROM nexent.model_record_t AS model
        WHERE model.tenant_id <> '' AND model.delete_flag = 'N'
          AND legacy.resource_type = 'model' AND legacy.resource_id = model.model_id::text
          AND legacy.tenant_id = '' AND legacy.scope = 'all' AND legacy.action = 'use'
          AND legacy.group_id IS NULL AND legacy.delete_flag = 'N'
          AND legacy.created_by = '' AND legacy.updated_by = ''
          AND NOT EXISTS (
              SELECT 1 FROM nexent.schema_migrations
              WHERE migration_id = 'v2.9.0_021_permission_evolution.sql'
                AND executed_at <= legacy.create_time
          )
          AND NOT EXISTS (
              SELECT 1 FROM nexent.resource_grant_t AS current_grant
              WHERE current_grant.resource_type = 'model' AND current_grant.resource_id = legacy.resource_id
                AND current_grant.tenant_id = model.tenant_id
          );

        -- Cover only models registered between the initial grant migration
        -- and the rollout of model grant writes.
        INSERT INTO nexent.resource_grant_t
            (tenant_id, resource_type, resource_id, scope, action, created_by, updated_by)
        SELECT COALESCE(model.tenant_id, ''), 'model', model.model_id::text, 'all', 'use',
               COALESCE(model.created_by, ''), COALESCE(model.updated_by, '')
        FROM nexent.model_record_t AS model
        WHERE model.delete_flag = 'N'
          AND model.create_time > COALESCE(
              (SELECT executed_at FROM nexent.schema_migrations
               WHERE migration_id = 'v2.9.0_021_permission_evolution.sql'),
              (SELECT executed_at FROM nexent.schema_migrations
               WHERE migration_id = 'v2.9.1_023_permission_evolution.sql')
          )
          AND NOT EXISTS (
              SELECT 1 FROM nexent.schema_migrations
              WHERE migration_id = 'v2.9.1_023_model_grant_backfill.sql'
          )
          AND NOT EXISTS (
              SELECT 1 FROM nexent.resource_grant_t AS g
              WHERE g.tenant_id = COALESCE(model.tenant_id, '')
                AND g.resource_type = 'model' AND g.resource_id = model.model_id::text
          );
    END IF;

    -- Remove regenerated defaults even on replay. Global models have no tenant.
    DELETE FROM nexent.resource_grant_t AS legacy
    USING nexent.model_record_t AS model
    WHERE model.tenant_id <> ''
      AND legacy.resource_type = 'model' AND legacy.resource_id = model.model_id::text
      AND legacy.tenant_id = '' AND legacy.scope = 'all' AND legacy.action = 'use'
      AND legacy.group_id IS NULL AND legacy.delete_flag = 'N'
      AND legacy.created_by = '' AND legacy.updated_by = '';
END
$resource_grants$;
