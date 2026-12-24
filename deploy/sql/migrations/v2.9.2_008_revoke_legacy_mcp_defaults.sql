-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Earlier rollouts collapsed empty groups and NULL into the same public edit
-- default. Correct only legacy defaults, never later tenant sharing decisions.
DO $mcp_defaults$
BEGIN
    INSERT INTO nexent.schema_migrations (migration_id, checksum)
    VALUES ('__once_revoke_legacy_mcp_defaults_v1', 'one-shot-v1')
    ON CONFLICT (migration_id) DO NOTHING;
    IF NOT FOUND THEN
        RETURN;
    END IF;

    UPDATE nexent.resource_grant_t AS g
    SET delete_flag = 'Y', updated_by = 'migration:resource-grants', update_time = CURRENT_TIMESTAMP
    FROM nexent.mcp_record_t AS m
    WHERE g.tenant_id = m.tenant_id AND g.resource_type = 'mcp' AND g.resource_id = m.mcp_id::text
      AND g.scope = 'all' AND g.group_id IS NULL AND g.action = 'edit' AND g.delete_flag = 'N'
      AND g.create_time <= (
          -- The split and combined releases could already write explicit grants
          -- before the first version with the logical marker was installed.
          SELECT min(executed_at) FROM nexent.schema_migrations
          WHERE migration_id = '__once_tenant_resource_grants_v1'
             OR checksum IN ('aee7b90121fbe4d373690498c9158b4adf674283edf2e37e59fc7ca55b7687f8',
                             '3f8af3a434f40d49213d2fbbcea40a425fd5870e073be29516805cdc282efbf0')
      )
      AND (regexp_replace(to_jsonb(m)->>'group_ids', '[[:space:]\[\]"]', '', 'g') = ''
           OR upper(btrim(to_jsonb(m)->>'ingroup_permission')) = 'PRIVATE');
END
$mcp_defaults$;
