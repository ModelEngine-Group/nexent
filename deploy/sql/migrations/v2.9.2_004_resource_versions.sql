-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

BEGIN;

CREATE TABLE IF NOT EXISTS nexent.ag_resource_version_t (
    id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    kind VARCHAR(10) NOT NULL CHECK (kind IN ('skill','tool')),
    resource_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    parent_id INTEGER,
    agent_id INTEGER NOT NULL,
    binding_id INTEGER NOT NULL,
    candidate_id INTEGER,
    digest VARCHAR(64) NOT NULL,
    manifest JSONB NOT NULL,
    files JSONB,
    shared BOOLEAN NOT NULL DEFAULT FALSE,
    disabled BOOLEAN NOT NULL DEFAULT FALSE,
    created_by VARCHAR(100) NOT NULL,
    create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
CREATE TABLE IF NOT EXISTS nexent.ag_resource_event_t (
    id SERIAL PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    agent_id INTEGER NOT NULL,
    version_id INTEGER NOT NULL,
    previous_id INTEGER,
    action VARCHAR(20) NOT NULL,
    created_by VARCHAR(100) NOT NULL,
    create_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by VARCHAR(100),
    update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    delete_flag VARCHAR(1) NOT NULL DEFAULT 'N'
);
ALTER TABLE nexent.ag_skill_instance_t ADD COLUMN IF NOT EXISTS skill_version_id INTEGER;
ALTER TABLE nexent.ag_tool_instance_t ADD COLUMN IF NOT EXISTS tool_config_version_id INTEGER;
CREATE INDEX IF NOT EXISTS ix_skill_pin ON nexent.ag_skill_instance_t(tenant_id, skill_version_id, agent_id);
CREATE INDEX IF NOT EXISTS ix_tool_pin ON nexent.ag_tool_instance_t(tenant_id, tool_config_version_id, agent_id);
CREATE INDEX IF NOT EXISTS ix_resource_versions ON nexent.ag_resource_version_t(tenant_id, kind, resource_id, version_no);
CREATE INDEX IF NOT EXISTS ix_resource_origin ON nexent.ag_resource_version_t(tenant_id, agent_id, candidate_id);
CREATE INDEX IF NOT EXISTS ix_resource_events ON nexent.ag_resource_event_t(tenant_id, agent_id, version_id);
COMMENT ON TABLE nexent.ag_resource_version_t IS 'Immutable skill packages and shareable tool configuration, scoped by tenant and resource';
COMMENT ON COLUMN nexent.ag_resource_version_t.files IS 'Bounded base64 skill files, excluding private configuration';
COMMENT ON TABLE nexent.ag_resource_event_t IS 'Resource version adoption and sharing decisions';
COMMENT ON COLUMN nexent.ag_skill_instance_t.skill_version_id IS 'Pinned package; NULL for legacy bindings';
COMMENT ON COLUMN nexent.ag_tool_instance_t.tool_config_version_id IS 'Pinned public configuration; local values stay on binding';

COMMENT ON COLUMN nexent.ag_resource_version_t.id IS 'Stable resource version identifier';
COMMENT ON COLUMN nexent.ag_resource_version_t.kind IS 'Logical resource kind, skill or tool';
COMMENT ON COLUMN nexent.ag_resource_version_t.resource_id IS 'Catalog identity locked to serialize version allocation';
COMMENT ON COLUMN nexent.ag_resource_version_t.version_no IS 'Ordinal per tenant, resource kind and catalog identity';
COMMENT ON COLUMN nexent.ag_resource_version_t.parent_id IS 'Direct predecessor within the same resource or NULL at first capture';
COMMENT ON COLUMN nexent.ag_resource_version_t.binding_id IS 'Original skill or tool instance identifier';
COMMENT ON COLUMN nexent.ag_resource_version_t.candidate_id IS 'Approved evolution candidate if applicable';
COMMENT ON COLUMN nexent.ag_resource_version_t.digest IS 'SHA-256 of public manifest including file hashes';
COMMENT ON COLUMN nexent.ag_resource_version_t.manifest IS 'Skill description and hashes or whitelisted tool fields plus dependency signature';
COMMENT ON COLUMN nexent.ag_resource_version_t.shared IS 'Allow new selections by authorized agents in the same tenant';
COMMENT ON COLUMN nexent.ag_resource_version_t.disabled IS 'Block selection, execution and restoration';
COMMENT ON COLUMN nexent.ag_resource_version_t.tenant_id IS 'Tenant scope required on every reference';
COMMENT ON COLUMN nexent.ag_resource_version_t.agent_id IS 'Agent applying or authoring the resource version';
COMMENT ON COLUMN nexent.ag_resource_version_t.created_by IS 'Actor creating this record';
COMMENT ON COLUMN nexent.ag_resource_version_t.updated_by IS 'Actor changing visibility or availability';
COMMENT ON COLUMN nexent.ag_resource_version_t.create_time IS 'Creation timestamp';
COMMENT ON COLUMN nexent.ag_resource_version_t.update_time IS 'Last state change timestamp';
COMMENT ON COLUMN nexent.ag_resource_version_t.delete_flag IS 'Logical deletion marker, N for active rows';
COMMENT ON COLUMN nexent.ag_resource_event_t.id IS 'Stable resource audit event identifier';
COMMENT ON COLUMN nexent.ag_resource_event_t.version_id IS 'Released or selected version within the tenant';
COMMENT ON COLUMN nexent.ag_resource_event_t.previous_id IS 'Prior draft binding or parent version';
COMMENT ON COLUMN nexent.ag_resource_event_t.action IS 'Release, adoption, sharing or emergency lifecycle action';
COMMENT ON COLUMN nexent.ag_resource_event_t.tenant_id IS 'Tenant scope required on every reference';
COMMENT ON COLUMN nexent.ag_resource_event_t.agent_id IS 'Agent applying or authoring the resource version';
COMMENT ON COLUMN nexent.ag_resource_event_t.created_by IS 'Actor creating this record';
COMMENT ON COLUMN nexent.ag_resource_event_t.updated_by IS 'Actor changing visibility or availability';
COMMENT ON COLUMN nexent.ag_resource_event_t.create_time IS 'Creation timestamp';
COMMENT ON COLUMN nexent.ag_resource_event_t.update_time IS 'Last state change timestamp';
COMMENT ON COLUMN nexent.ag_resource_event_t.delete_flag IS 'Logical deletion marker, N for active rows';

COMMIT;
