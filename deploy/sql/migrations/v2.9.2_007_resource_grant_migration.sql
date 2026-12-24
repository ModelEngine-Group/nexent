-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- The permission migration creates the table and seeds model defaults.
CREATE INDEX IF NOT EXISTS idx_resource_grant_resource
    ON nexent.resource_grant_t (tenant_id, resource_type, resource_id);
CREATE INDEX IF NOT EXISTS idx_resource_grant_group
    ON nexent.resource_grant_t (tenant_id, group_id);

DO $resource_grants$
DECLARE
    marker_id CONSTANT text := '__once_tenant_resource_grants_v1';
    migration_actor CONSTANT text := 'migration:resource-grants';
    -- Only pre-marker deployments need the recorded checksums of the original
    -- scripts. Renaming or bundling SQL must not change the completion marker.
    split_started_at timestamptz;
    grants_started_at timestamptz;
    first_activation boolean;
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
    SET created_by = owners.owner_id, updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
    FROM owners
    WHERE g.tenant_id = owners.tenant_id AND g.resource_type = owners.resource_type
      AND g.resource_id = owners.resource_id AND g.delete_flag = 'N'
      AND g.created_by = '' AND g.updated_by = '' AND owners.owner_id <> '';

    -- Claim the one-time transfer in the same transaction as the grant writes.
    INSERT INTO nexent.schema_migrations (migration_id, checksum)
    VALUES (marker_id, 'one-shot-v1')
    ON CONFLICT (migration_id) DO NOTHING;
    first_activation := FOUND;

    -- Until explicit grants go live, the legacy fields are authoritative. A
    -- previous split or combined rollout already accepted explicit edits.
    IF first_activation AND NOT EXISTS (
        SELECT 1 FROM nexent.schema_migrations
        WHERE checksum IN ('aee7b90121fbe4d373690498c9158b4adf674283edf2e37e59fc7ca55b7687f8',
                           '3f8af3a434f40d49213d2fbbcea40a425fd5870e073be29516805cdc282efbf0')
    ) THEN
        WITH resources AS (
            SELECT tenant_id, 'kb' AS kind, index_name AS key, created_by AS owner_id, to_jsonb(k) AS data
            FROM nexent.knowledge_record_t k
            UNION ALL
            SELECT tenant_id, 'aidp_kb', kb_id, COALESCE(NULLIF(created_by, ''), owner_user_id), to_jsonb(a)
            FROM nexent.aidp_kb_permission_t a
            UNION ALL
            SELECT tenant_id, 'agent', agent_id::text, created_by, to_jsonb(a)
            FROM nexent.ag_tenant_agent_t a
            UNION ALL
            SELECT tenant_id, 'mcp', mcp_id::text, COALESCE(NULLIF(created_by, ''), user_id), to_jsonb(m)
            FROM nexent.mcp_record_t m
            UNION ALL
            SELECT tenant_id, 'skill', skill_id::text, created_by, to_jsonb(s)
            FROM nexent.ag_skill_info_t s
        ), legacy AS (
            SELECT tenant_id, kind, key, COALESCE(owner_id, '') AS owner_id,
                   data->>'version_no' AS version_no,
                   data->>'delete_flag' AS deleted, data->>'group_ids' AS groups,
                   UPPER(COALESCE(NULLIF(btrim(data->>'ingroup_permission'), ''), 'READ_ONLY')) AS permission
            FROM resources
            WHERE tenant_id IS NOT NULL AND key IS NOT NULL AND data ? 'group_ids'
        ), desired AS (
            SELECT l.tenant_id, l.kind, l.key, 'groups' AS scope, grp.group_id,
                   CASE WHEN bool_or(l.permission = 'EDIT') THEN 'edit' ELSE 'view' END AS action,
                   min(l.owner_id) AS owner_id
            FROM legacy l
            CROSS JOIN LATERAL regexp_split_to_table(btrim(l.groups, '[]'), ',') AS token(value)
            JOIN nexent.tenant_group_info_t grp ON grp.tenant_id = l.tenant_id AND grp.delete_flag = 'N'
                AND grp.group_id = CASE WHEN btrim(token.value, ' "') ~ '^[0-9]{1,10}$'
                                        THEN btrim(token.value, ' "')::bigint END
            WHERE l.deleted = 'N' AND l.permission IN ('READ_ONLY', 'EDIT')
              -- Only the draft defines access. Keep snapshots in legacy so
              -- retired can also revoke grants imported for a missing draft.
              AND (l.kind <> 'agent' OR l.version_no = '0')
            GROUP BY l.tenant_id, l.kind, l.key, grp.group_id
            UNION ALL
            SELECT tenant_id, kind, key, 'all', NULL, 'edit', owner_id
            FROM legacy
            WHERE kind = 'mcp' AND deleted = 'N' AND groups IS NULL AND permission IN ('READ_ONLY', 'EDIT')
        ), retired AS (
            UPDATE nexent.resource_grant_t g
            SET delete_flag = 'Y', updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
            FROM legacy l
            WHERE (g.tenant_id, g.resource_type, g.resource_id) = (l.tenant_id, l.kind, l.key)
              AND g.delete_flag = 'N' AND NOT EXISTS (
                  SELECT 1 FROM desired d
                  WHERE (d.tenant_id, d.kind, d.key, d.scope, d.action) =
                        (g.tenant_id, g.resource_type, g.resource_id, g.scope, g.action)
                    AND d.group_id IS NOT DISTINCT FROM g.group_id
              )
        )
        INSERT INTO nexent.resource_grant_t
            (tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by)
        SELECT d.tenant_id, d.kind, d.key, d.scope, d.group_id, d.action, d.owner_id, migration_actor
        FROM desired d
        WHERE NOT EXISTS (
            SELECT 1 FROM nexent.resource_grant_t g
            WHERE (g.tenant_id, g.resource_type, g.resource_id, g.scope, g.action) =
                  (d.tenant_id, d.kind, d.key, d.scope, d.action)
              AND g.group_id IS NOT DISTINCT FROM d.group_id AND g.delete_flag = 'N'
        );
    END IF;

    -- The split cleanup and the original combined rollout already transferred
    -- defaults. Missing grants on those installations can be revocations.
    IF first_activation AND NOT EXISTS (
        SELECT 1 FROM nexent.schema_migrations
        WHERE checksum IN ('7d81edb6c1b39733b6d19a80fc57167d83272a01c37fbab764e0890b1d1890db',
                           '3f8af3a434f40d49213d2fbbcea40a425fd5870e073be29516805cdc282efbf0')
    ) THEN
        SELECT min(executed_at) INTO split_started_at FROM nexent.schema_migrations
        WHERE checksum = 'aee7b90121fbe4d373690498c9158b4adf674283edf2e37e59fc7ca55b7687f8';
        SELECT COALESCE(split_started_at, min(executed_at)) INTO grants_started_at
        FROM nexent.schema_migrations
        WHERE checksum = '15ec905816cbb95a50f971350b9caddc6cf79d4693cd9fda1d0d57527b61946f';

        -- Transfer only defaults that predate tenant-aware grants. The base
        -- migration can also recreate empty-tenant defaults during a replay.
        UPDATE nexent.resource_grant_t AS legacy
        SET tenant_id = model.tenant_id, updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
        FROM nexent.model_record_t AS model
        WHERE model.tenant_id <> '' AND model.delete_flag = 'N'
          AND legacy.resource_type = 'model' AND legacy.resource_id = model.model_id::text
          AND legacy.tenant_id = '' AND legacy.scope = 'all' AND legacy.action = 'use'
          AND legacy.group_id IS NULL AND legacy.delete_flag = 'N'
          AND legacy.created_by = '' AND legacy.updated_by = ''
          AND (split_started_at IS NULL OR legacy.create_time < split_started_at)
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
          AND model.create_time > grants_started_at
          -- Both historical backfill revisions may precede a revocation.
          AND NOT EXISTS (
              SELECT 1 FROM nexent.schema_migrations
              WHERE checksum IN ('108939e0a91768503ef31dc8fe8add8362d96c751df92ad6fa17ca4c1fdf9743',
                                 'e5bd69f2c26ff942b326a439cbf03f8f9a2466af049954dc7b995a14f1a64679')
          )
          AND NOT EXISTS (
              SELECT 1 FROM nexent.resource_grant_t AS g
              WHERE g.tenant_id = COALESCE(model.tenant_id, '')
                AND g.resource_type = 'model' AND g.resource_id = model.model_id::text
          );
    END IF;

    -- Remove regenerated defaults even on replay. Global models have no tenant.
    UPDATE nexent.resource_grant_t AS legacy
    SET delete_flag = 'Y', updated_by = migration_actor, update_time = CURRENT_TIMESTAMP
    FROM nexent.model_record_t AS model
    WHERE model.tenant_id <> ''
      AND legacy.resource_type = 'model' AND legacy.resource_id = model.model_id::text
      AND legacy.tenant_id = '' AND legacy.scope = 'all' AND legacy.action = 'use'
      AND legacy.group_id IS NULL AND legacy.delete_flag = 'N'
      AND legacy.created_by = '' AND legacy.updated_by = '';
END
$resource_grants$;
