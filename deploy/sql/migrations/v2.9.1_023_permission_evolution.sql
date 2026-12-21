-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Preserve the legacy permission catalog and backfill resource grants.
ALTER TABLE nexent.role_permission_t
    ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(100) NOT NULL DEFAULT '';
COMMENT ON COLUMN nexent.role_permission_t.tenant_id IS 'Owning tenant identifier; empty for built-in role grants';

CREATE TABLE IF NOT EXISTS nexent.resource_grant_t (
    grant_id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    resource_type VARCHAR(30) NOT NULL,
    resource_id VARCHAR(128) NOT NULL,
    scope VARCHAR(20) NOT NULL,
    group_id INTEGER,
    action VARCHAR(30) NOT NULL,
    created_by VARCHAR(100) NOT NULL DEFAULT '',
    create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100) NOT NULL DEFAULT '',
    update_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N',
    CONSTRAINT resource_grant_scope_group_ck CHECK (
        (scope = 'groups' AND group_id IS NOT NULL) OR (scope = 'all' AND group_id IS NULL)
    )
);

COMMENT ON TABLE nexent.resource_grant_t IS 'Explicit resource access grants for tenant groups or all users';
COMMENT ON COLUMN nexent.resource_grant_t.grant_id IS 'Technical identifier of a resource grant';
COMMENT ON COLUMN nexent.resource_grant_t.tenant_id IS 'Tenant that owns the resource; empty for global models';
COMMENT ON COLUMN nexent.resource_grant_t.resource_type IS 'Resource kind: kb, aidp_kb, agent, mcp, skill, or model';
COMMENT ON COLUMN nexent.resource_grant_t.resource_id IS 'Identifier of the resource within its kind';
COMMENT ON COLUMN nexent.resource_grant_t.scope IS 'Grant audience: groups or all';
COMMENT ON COLUMN nexent.resource_grant_t.group_id IS 'Tenant group identifier; null when the grant applies to all users';
COMMENT ON COLUMN nexent.resource_grant_t.action IS 'Allowed resource action: view, edit, or use';
COMMENT ON COLUMN nexent.resource_grant_t.created_by IS 'Identifier of the actor that supplied the original grant';
COMMENT ON COLUMN nexent.resource_grant_t.create_time IS 'Time this grant record was created';
COMMENT ON COLUMN nexent.resource_grant_t.updated_by IS 'Identifier of the last actor that updated the grant';
COMMENT ON COLUMN nexent.resource_grant_t.update_time IS 'Time of the most recent grant update';
COMMENT ON COLUMN nexent.resource_grant_t.delete_flag IS 'Audit marker; active grants use N and obsolete grants are removed';

CREATE INDEX IF NOT EXISTS ix_resource_grant_resource_active
    ON nexent.resource_grant_t (resource_type, resource_id, tenant_id) WHERE delete_flag = 'N';
CREATE INDEX IF NOT EXISTS ix_resource_grant_group_active
    ON nexent.resource_grant_t (group_id) WHERE group_id IS NOT NULL AND delete_flag = 'N';

-- Read legacy fields through row JSON so a future replay also works after
-- their removal. Ignore stale and cross-tenant group IDs to avoid granting access.
WITH legacy_resources AS (
    SELECT 'kb' AS resource_type, index_name AS resource_id, tenant_id,
           created_by, to_jsonb(kb) AS legacy
    FROM nexent.knowledge_record_t AS kb WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'aidp_kb', kb_id, tenant_id, COALESCE(created_by, owner_user_id), to_jsonb(kb)
    FROM nexent.aidp_kb_permission_t AS kb WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'agent', agent_id::text, tenant_id, created_by, to_jsonb(agent)
    FROM nexent.ag_tenant_agent_t AS agent WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'mcp', mcp_id::text, tenant_id, created_by, to_jsonb(mcp)
    FROM nexent.mcp_record_t AS mcp WHERE delete_flag = 'N'
    UNION ALL
    SELECT 'skill', skill_id::text, tenant_id, created_by, to_jsonb(skill)
    FROM nexent.ag_skill_info_t AS skill WHERE delete_flag = 'N'
), normalized AS (
    SELECT resource_type, resource_id, tenant_id, COALESCE(created_by, '') AS actor_id,
           UPPER(COALESCE(NULLIF(btrim(legacy->>'ingroup_permission'), ''), 'READ_ONLY')) AS permission,
           regexp_replace(COALESCE(legacy->>'group_ids', ''), '[[:space:]\[\]"]', '', 'g') AS groups
    FROM legacy_resources
    WHERE resource_id IS NOT NULL AND tenant_id IS NOT NULL AND legacy ? 'group_ids'
), group_grants AS (
    SELECT n.resource_type, n.resource_id, n.tenant_id, g.group_id,
           CASE WHEN bool_or(n.permission = 'EDIT') THEN 'edit' ELSE 'view' END AS action,
           MIN(n.actor_id) AS actor_id
    FROM normalized AS n
    CROSS JOIN LATERAL regexp_split_to_table(n.groups, ',') AS group_token(value)
    JOIN nexent.tenant_group_info_t AS g
        ON g.group_id = CASE WHEN group_token.value ~ '^[0-9]{1,10}$' THEN group_token.value::BIGINT END
        AND g.tenant_id = n.tenant_id AND g.delete_flag = 'N'
    WHERE n.permission IN ('READ_ONLY', 'EDIT')
    GROUP BY n.resource_type, n.resource_id, n.tenant_id, g.group_id
), proposed AS (
    SELECT tenant_id, resource_type, resource_id, 'groups' AS scope, group_id, action, actor_id
    FROM group_grants
    UNION ALL
    SELECT tenant_id, resource_type, resource_id, 'all', NULL, 'edit', actor_id
    FROM normalized WHERE resource_type = 'mcp' AND groups = ''
    UNION ALL
    SELECT '', 'model', model_id::text, 'all', NULL, 'use', ''
    FROM nexent.model_record_t WHERE delete_flag = 'N'
)
INSERT INTO nexent.resource_grant_t (
    tenant_id, resource_type, resource_id, scope, group_id, action, created_by, updated_by
)
SELECT DISTINCT p.tenant_id, p.resource_type, p.resource_id, p.scope, p.group_id, p.action, p.actor_id, p.actor_id
FROM proposed AS p
WHERE NOT EXISTS (
    SELECT 1 FROM nexent.resource_grant_t AS existing
    WHERE existing.tenant_id = p.tenant_id
        AND existing.resource_type = p.resource_type
        AND existing.resource_id = p.resource_id
        AND existing.delete_flag = 'N'
        AND (p.scope = 'all' OR (existing.scope = p.scope AND existing.group_id = p.group_id))
);

ALTER TABLE nexent.user_account_t
    ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT FALSE;
COMMENT ON COLUMN nexent.user_account_t.must_change_password IS 'Restrict the account until its temporary password is changed';
