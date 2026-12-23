-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Custom roles and tenant-aware permissions.

BEGIN;

-- 1) Custom role table, its technical primary key and the custom-role code sequence.
-- role_record_id is the technical row identity; role_id is the role code the rest
-- of the system references (built-in short codes and R<number> for custom roles).
-- Built-in roles use the same empty-string tenant marker as role_permission_t
-- so joins between the two tables never miss rows on NULL vs '' mismatch.
CREATE TABLE IF NOT EXISTS nexent.role_tenant_t (
    role_record_id SERIAL PRIMARY KEY,
    role_id VARCHAR(30) NOT NULL,
    tenant_id VARCHAR(100) NOT NULL DEFAULT '',
    role_name VARCHAR(50) NOT NULL,
    description VARCHAR(200),
    is_builtin BOOLEAN NOT NULL DEFAULT FALSE,
    created_by VARCHAR(100),
    create_time TIMESTAMP(6) WITHOUT TIME ZONE DEFAULT NOW(),
    updated_by VARCHAR(100),
    update_time TIMESTAMP(6) WITHOUT TIME ZONE DEFAULT NOW(),
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
COMMENT ON TABLE nexent.role_tenant_t IS 'Built-in and tenant-defined roles.';
COMMENT ON COLUMN nexent.role_tenant_t.role_record_id IS 'Technical row identity, auto-increment primary key; never referenced by business code';
COMMENT ON COLUMN nexent.role_tenant_t.role_id IS 'Role code used across the system: a built-in code (SU, ADMIN, DEV, USER, OPS, ASSET_OWNER) or R<number> for a custom role. Uniqueness is enforced by the identity service layer.';
COMMENT ON COLUMN nexent.role_tenant_t.tenant_id IS 'Owning tenant ID; empty string for built-in roles, same marker as role_permission_t.tenant_id. The is_builtin <-> empty tenant invariant is enforced in the identity service layer.';
COMMENT ON COLUMN nexent.role_tenant_t.role_name IS 'Role display name, unique among the active roles of one tenant';
COMMENT ON COLUMN nexent.role_tenant_t.description IS 'What the role is for, shown when the role is assigned';
COMMENT ON COLUMN nexent.role_tenant_t.is_builtin IS 'Whether the role is built in; built-in roles cannot be edited or deleted';
COMMENT ON COLUMN nexent.role_tenant_t.created_by IS 'Creator ID, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.create_time IS 'Creation time, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.updated_by IS 'Last updater ID, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.update_time IS 'Last update time, audit field';
COMMENT ON COLUMN nexent.role_tenant_t.delete_flag IS 'When deleted by user frontend, delete flag will be set to true, achieving soft delete effect. Optional values Y/N';
CREATE INDEX IF NOT EXISTS ix_role_tenant_t_tenant_active
    ON nexent.role_tenant_t (tenant_id, delete_flag);

CREATE SEQUENCE IF NOT EXISTS nexent.role_tenant_t_custom_role_id_seq;

-- Deployments that already ran an earlier revision of this migration created the
-- table with role_id as the primary key. Move the primary key to the technical
-- role_record_id column and keep role_id as the referenced role code.
ALTER TABLE nexent.role_tenant_t
    ADD COLUMN IF NOT EXISTS role_record_id INTEGER;
CREATE SEQUENCE IF NOT EXISTS nexent.role_tenant_t_role_record_id_seq;
ALTER TABLE nexent.role_tenant_t
    ALTER COLUMN role_record_id SET DEFAULT nextval('nexent.role_tenant_t_role_record_id_seq');
ALTER SEQUENCE nexent.role_tenant_t_role_record_id_seq OWNED BY nexent.role_tenant_t.role_record_id;
UPDATE nexent.role_tenant_t SET role_record_id = nextval('nexent.role_tenant_t_role_record_id_seq')
WHERE role_record_id IS NULL;
ALTER TABLE nexent.role_tenant_t ALTER COLUMN role_record_id SET NOT NULL;
ALTER TABLE nexent.role_tenant_t DROP CONSTRAINT IF EXISTS role_t_pkey;
ALTER TABLE nexent.role_tenant_t DROP CONSTRAINT IF EXISTS role_tenant_t_pkey;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'role_tenant_t_pkey' AND conrelid = 'nexent.role_tenant_t'::regclass
    ) THEN
        ALTER TABLE nexent.role_tenant_t ADD CONSTRAINT role_tenant_t_pkey PRIMARY KEY (role_record_id);
    END IF;
END
$$;
-- Role codes stay unique without a database unique constraint: the identity
-- service layer rejects duplicates under a tenant advisory lock.
CREATE INDEX IF NOT EXISTS ix_role_tenant_t_role_id ON nexent.role_tenant_t (role_id);

INSERT INTO nexent.role_tenant_t (role_id, tenant_id, role_name, description, is_builtin, delete_flag)
SELECT seed.role_id, seed.tenant_id, seed.role_name, seed.description, seed.is_builtin, seed.delete_flag
FROM (VALUES
    ('SU', '', '超级管理员', '平台最高权限，负责租户与全局系统管理', TRUE, 'N'),
    ('ADMIN', '', '管理员', '租户管理员，管理本租户成员、资产与配置', TRUE, 'N'),
    ('DEV', '', '开发者', '开发者，创建与调试智能体、知识库等资产', TRUE, 'N'),
    ('USER', '', '普通用户', '普通用户，使用被授权的智能体与资源', TRUE, 'N'),
    ('OPS', '', '运维人员', '运维人员，查看运维监控与系统运行状态，并可刷新监控数据', TRUE, 'N'),
    ('ASSET_OWNER', '', '资产所有者', '资产所有者，管理自己创建的资产', TRUE, 'N')
) AS seed(role_id, tenant_id, role_name, description, is_builtin, delete_flag)
WHERE NOT EXISTS (
    SELECT 1 FROM nexent.role_tenant_t existing WHERE existing.role_id = seed.role_id
);

-- Deployments that already ran an earlier revision of this migration seeded
-- built-in roles with NULL; converge them onto the empty-string marker.
UPDATE nexent.role_tenant_t SET tenant_id = '' WHERE is_builtin AND tenant_id IS NULL;
ALTER TABLE nexent.role_tenant_t ALTER COLUMN tenant_id SET DEFAULT '';
ALTER TABLE nexent.role_tenant_t ALTER COLUMN tenant_id SET NOT NULL;

-- 2) Permission points become tenant-aware; resource points are rewritten from the catalog.
ALTER TABLE nexent.role_permission_t
    ADD COLUMN IF NOT EXISTS tenant_id VARCHAR(100) NOT NULL DEFAULT '';

COMMENT ON COLUMN nexent.role_permission_t.tenant_id IS 'Tenant for custom grants, empty for built-in grants.';

DELETE FROM nexent.role_permission_t
WHERE permission_category = 'RESOURCE' AND tenant_id = ''
  AND user_role IN ('SU', 'ADMIN', 'DEV', 'USER', 'OPS', 'ASSET_OWNER');

INSERT INTO nexent.role_permission_t (user_role, permission_category, permission_type, permission_subtype, tenant_id)
VALUES
    ('ADMIN','RESOURCE','model','use',''),
    ('ADMIN','RESOURCE','kb','view',''),
    ('ADMIN','RESOURCE','kb','create',''),
    ('ADMIN','RESOURCE','kb','edit',''),
    ('ADMIN','RESOURCE','kb','delete',''),
    ('ADMIN','RESOURCE','kb','full_scope',''),
    ('ADMIN','RESOURCE','agent','view',''),
    ('ADMIN','RESOURCE','agent','create',''),
    ('ADMIN','RESOURCE','agent','edit',''),
    ('ADMIN','RESOURCE','agent','delete',''),
    ('ADMIN','RESOURCE','agent','full_scope',''),
    ('ADMIN','RESOURCE','model','view',''),
    ('ADMIN','RESOURCE','model','create',''),
    ('ADMIN','RESOURCE','model','edit',''),
    ('ADMIN','RESOURCE','model','delete',''),
    ('ADMIN','RESOURCE','model','full_scope',''),
    ('ADMIN','RESOURCE','mem.tenant','view',''),
    ('ADMIN','RESOURCE','mem.tenant','create',''),
    ('ADMIN','RESOURCE','mem.tenant','edit',''),
    ('ADMIN','RESOURCE','mem.tenant','delete',''),
    ('ADMIN','RESOURCE','evaluation','view',''),
    ('ADMIN','RESOURCE','evaluation','create',''),
    ('ADMIN','RESOURCE','evaluation','edit',''),
    ('ADMIN','RESOURCE','evaluation','delete',''),
    ('ADMIN','RESOURCE','evaluation','full_scope',''),
    ('ADMIN','RESOURCE','agent_market','view',''),
    ('ADMIN','RESOURCE','agent_market','create',''),
    ('ADMIN','RESOURCE','agent_market','edit',''),
    ('ADMIN','RESOURCE','agent_market','delete',''),
    ('ADMIN','RESOURCE','agent_market','full_scope',''),
    ('ADMIN','RESOURCE','agent_market','audit',''),
    ('ADMIN','RESOURCE','mcp_market','view',''),
    ('ADMIN','RESOURCE','mcp_market','create',''),
    ('ADMIN','RESOURCE','mcp_market','edit',''),
    ('ADMIN','RESOURCE','mcp_market','delete',''),
    ('ADMIN','RESOURCE','mcp_market','full_scope',''),
    ('ADMIN','RESOURCE','mcp_market','audit',''),
    ('ADMIN','RESOURCE','mcp','view',''),
    ('ADMIN','RESOURCE','mcp','create',''),
    ('ADMIN','RESOURCE','mcp','edit',''),
    ('ADMIN','RESOURCE','mcp','delete',''),
    ('ADMIN','RESOURCE','mcp','full_scope',''),
    ('ADMIN','RESOURCE','skill_market','view',''),
    ('ADMIN','RESOURCE','skill_market','create',''),
    ('ADMIN','RESOURCE','skill_market','edit',''),
    ('ADMIN','RESOURCE','skill_market','delete',''),
    ('ADMIN','RESOURCE','skill_market','full_scope',''),
    ('ADMIN','RESOURCE','skill_market','audit',''),
    ('ADMIN','RESOURCE','skill','view',''),
    ('ADMIN','RESOURCE','skill','create',''),
    ('ADMIN','RESOURCE','skill','edit',''),
    ('ADMIN','RESOURCE','skill','delete',''),
    ('ADMIN','RESOURCE','skill','full_scope',''),
    ('ADMIN','RESOURCE','tag_library','view',''),
    ('ADMIN','RESOURCE','tag_library','create',''),
    ('ADMIN','RESOURCE','tag_library','edit',''),
    ('ADMIN','RESOURCE','tag_library','delete',''),
    ('ADMIN','RESOURCE','tag_library','full_scope',''),
    ('ADMIN','RESOURCE','user','view',''),
    ('ADMIN','RESOURCE','user','full_scope',''),
    ('ADMIN','RESOURCE','api_key','view',''),
    ('ADMIN','RESOURCE','api_key','create',''),
    ('ADMIN','RESOURCE','api_key','edit',''),
    ('ADMIN','RESOURCE','api_key','delete',''),
    ('ADMIN','RESOURCE','api_key','full_scope',''),
    ('ADMIN','RESOURCE','group','view',''),
    ('ADMIN','RESOURCE','group','full_scope',''),
    ('ADMIN','RESOURCE','tenant.invite','view',''),
    ('ADMIN','RESOURCE','tenant.invite','create',''),
    ('ADMIN','RESOURCE','tenant.invite','edit',''),
    ('ADMIN','RESOURCE','tenant.invite','delete',''),
    ('ADMIN','RESOURCE','tenant.invite','full_scope',''),
    -- Legacy read paths query role_permission_t directly without the SDK
    -- super-admin bypass; keep the pre-catalog capacity grants for ADMIN/SU.
    ('ADMIN','RESOURCE','kb.capacity','read',''),
    ('ADMIN','RESOURCE','kb.capacity','manage',''),
    ('SU','RESOURCE','kb.capacity','read',''),
    ('SU','RESOURCE','kb.capacity','manage',''),
    ('SU','RESOURCE','agent','create',''),
    ('SU','RESOURCE','skill','create',''),
    ('DEV','RESOURCE','model','use',''),
    ('DEV','RESOURCE','kb','view',''),
    ('DEV','RESOURCE','kb','create',''),
    ('DEV','RESOURCE','kb','edit',''),
    ('DEV','RESOURCE','kb','delete',''),
    ('DEV','RESOURCE','agent','view',''),
    ('DEV','RESOURCE','agent','create',''),
    ('DEV','RESOURCE','agent','edit',''),
    ('DEV','RESOURCE','agent','delete',''),
    ('DEV','RESOURCE','model','view',''),
    ('DEV','RESOURCE','evaluation','view',''),
    ('DEV','RESOURCE','evaluation','create',''),
    ('DEV','RESOURCE','evaluation','edit',''),
    ('DEV','RESOURCE','evaluation','delete',''),
    ('DEV','RESOURCE','agent_market','view',''),
    ('DEV','RESOURCE','agent_market','create',''),
    ('DEV','RESOURCE','agent_market','edit',''),
    ('DEV','RESOURCE','agent_market','delete',''),
    ('DEV','RESOURCE','mcp_market','view',''),
    ('DEV','RESOURCE','mcp_market','create',''),
    ('DEV','RESOURCE','mcp_market','edit',''),
    ('DEV','RESOURCE','mcp_market','delete',''),
    ('DEV','RESOURCE','mcp','view',''),
    ('DEV','RESOURCE','mcp','create',''),
    ('DEV','RESOURCE','mcp','edit',''),
    ('DEV','RESOURCE','mcp','delete',''),
    ('DEV','RESOURCE','skill_market','view',''),
    ('DEV','RESOURCE','skill_market','create',''),
    ('DEV','RESOURCE','skill_market','edit',''),
    ('DEV','RESOURCE','skill_market','delete',''),
    ('DEV','RESOURCE','skill','view',''),
    ('DEV','RESOURCE','skill','create',''),
    ('DEV','RESOURCE','skill','edit',''),
    ('DEV','RESOURCE','skill','delete',''),
    ('DEV','RESOURCE','tag_library','view',''),
    ('DEV','RESOURCE','user','view',''),
    ('DEV','RESOURCE','group','view',''),
    ('USER','RESOURCE','model','use',''),
    ('USER','RESOURCE','kb','view',''),
    ('USER','RESOURCE','kb','create',''),
    ('USER','RESOURCE','kb','edit',''),
    ('USER','RESOURCE','kb','delete',''),
    ('USER','RESOURCE','agent','view',''),
    ('USER','RESOURCE','model','view',''),
    ('USER','RESOURCE','agent_market','view',''),
    ('USER','RESOURCE','mcp_market','view',''),
    ('USER','RESOURCE','mcp_market','create',''),
    ('USER','RESOURCE','mcp_market','edit',''),
    ('USER','RESOURCE','mcp_market','delete',''),
    ('USER','RESOURCE','mcp','view',''),
    ('USER','RESOURCE','mcp','create',''),
    ('USER','RESOURCE','mcp','edit',''),
    ('USER','RESOURCE','mcp','delete',''),
    ('USER','RESOURCE','skill','view',''),
    ('USER','RESOURCE','tag_library','view',''),
    ('USER','RESOURCE','user','view',''),
    ('USER','RESOURCE','group','view',''),
    ('OPS','RESOURCE','agent','view',''),
    ('OPS','RESOURCE','model','view',''),
    ('OPS','RESOURCE','mcp','view',''),
    ('OPS','RESOURCE','skill','view',''),
    ('OPS','RESOURCE','tag_library','view',''),
    ('OPS','RESOURCE','user','view',''),
    ('OPS','RESOURCE','api_key','view',''),
    ('OPS','RESOURCE','group','view',''),
    ('OPS','RESOURCE','tenant.invite','view',''),
    ('ASSET_OWNER','RESOURCE','model','use',''),
    ('ASSET_OWNER','RESOURCE','kb','view',''),
    ('ASSET_OWNER','RESOURCE','kb','create',''),
    ('ASSET_OWNER','RESOURCE','kb','edit',''),
    ('ASSET_OWNER','RESOURCE','kb','delete',''),
    ('ASSET_OWNER','RESOURCE','kb','full_scope',''),
    ('ASSET_OWNER','RESOURCE','agent','view',''),
    ('ASSET_OWNER','RESOURCE','agent','create',''),
    ('ASSET_OWNER','RESOURCE','agent','edit',''),
    ('ASSET_OWNER','RESOURCE','agent','delete',''),
    ('ASSET_OWNER','RESOURCE','agent','full_scope',''),
    ('ASSET_OWNER','RESOURCE','model','view',''),
    ('ASSET_OWNER','RESOURCE','model','create',''),
    ('ASSET_OWNER','RESOURCE','model','edit',''),
    ('ASSET_OWNER','RESOURCE','model','delete',''),
    ('ASSET_OWNER','RESOURCE','model','full_scope',''),
    ('ASSET_OWNER','RESOURCE','mem.tenant','view',''),
    ('ASSET_OWNER','RESOURCE','mem.tenant','edit',''),
    ('ASSET_OWNER','RESOURCE','evaluation','view',''),
    ('ASSET_OWNER','RESOURCE','evaluation','create',''),
    ('ASSET_OWNER','RESOURCE','evaluation','edit',''),
    ('ASSET_OWNER','RESOURCE','evaluation','delete',''),
    ('ASSET_OWNER','RESOURCE','evaluation','full_scope',''),
    ('ASSET_OWNER','RESOURCE','agent_market','view',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','view',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','create',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','edit',''),
    ('ASSET_OWNER','RESOURCE','mcp_market','delete',''),
    ('ASSET_OWNER','RESOURCE','mcp','view',''),
    ('ASSET_OWNER','RESOURCE','mcp','create',''),
    ('ASSET_OWNER','RESOURCE','mcp','edit',''),
    ('ASSET_OWNER','RESOURCE','mcp','delete',''),
    ('ASSET_OWNER','RESOURCE','mcp','full_scope',''),
    ('ASSET_OWNER','RESOURCE','skill_market','view',''),
    ('ASSET_OWNER','RESOURCE','skill','view',''),
    ('ASSET_OWNER','RESOURCE','skill','create',''),
    ('ASSET_OWNER','RESOURCE','skill','edit',''),
    ('ASSET_OWNER','RESOURCE','skill','delete',''),
    ('ASSET_OWNER','RESOURCE','skill','full_scope',''),
    ('ASSET_OWNER','RESOURCE','tag_library','view',''),
    ('ASSET_OWNER','RESOURCE','tag_library','create',''),
    ('ASSET_OWNER','RESOURCE','tag_library','edit',''),
    ('ASSET_OWNER','RESOURCE','tag_library','delete',''),
    ('ASSET_OWNER','RESOURCE','user','view',''),
    ('ASSET_OWNER','RESOURCE','group','view',''),
    ('ADMIN','RESOURCE','kb.groups','read',''),
    ('ADMIN','RESOURCE','kb.groups','update',''),
    ('ADMIN','RESOURCE','kb.groups','delete',''),
    ('ADMIN','RESOURCE','mem.provider','read',''),
    ('ADMIN','RESOURCE','mem.provider','create',''),
    ('ADMIN','RESOURCE','mem.provider','update',''),
    ('ADMIN','RESOURCE','mem.provider','delete',''),
    ('DEV','RESOURCE','kb.groups','read',''),
    ('DEV','RESOURCE','kb.groups','update',''),
    ('DEV','RESOURCE','kb.groups','delete',''),
    ('OPS','RESOURCE','ops.dashboard','read',''),
    ('OPS','RESOURCE','ops.dashboard','create',''),
    ('OPS','RESOURCE','ops.dashboard','update',''),
    ('OPS','RESOURCE','ops.dashboard','delete',''),
    ('OPS','RESOURCE','resource.inventory','read','');

COMMIT;
