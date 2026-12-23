-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

BEGIN;
ALTER TABLE nexent.ag_resource_version_t
    ALTER COLUMN agent_id DROP NOT NULL,
    ALTER COLUMN binding_id DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS catalog BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE nexent.ag_resource_event_t ALTER COLUMN agent_id DROP NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_catalog_snapshot
    ON nexent.ag_resource_version_t (tenant_id, resource_id)
    WHERE kind = 'skill' AND catalog AND delete_flag = 'N';
COMMENT ON COLUMN nexent.ag_resource_version_t.catalog IS 'Immutable package currently mirrored in the editable skill directory';
COMMENT ON COLUMN nexent.ag_resource_version_t.agent_id IS 'Publishing agent, null for independent skill saves';
COMMENT ON COLUMN nexent.ag_resource_version_t.binding_id IS 'Publishing binding, null for independent skill saves';
COMMENT ON COLUMN nexent.ag_resource_event_t.agent_id IS 'Agent acting on a version, null for independent skill saves';
COMMIT;
