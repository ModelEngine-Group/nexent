-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.ag_skill_instance_t
    ADD COLUMN IF NOT EXISTS uses_shared_tool_config boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS selected_tool_ids integer[];

COMMENT ON COLUMN nexent.ag_skill_instance_t.uses_shared_tool_config IS
    'The Agent version uses a paired explicit Tool instance for this Skill configuration';
COMMENT ON COLUMN nexent.ag_skill_instance_t.selected_tool_ids IS
    'Tool IDs explicitly selected for this versioned Skill binding; NULL preserves legacy selection.';

ALTER TABLE nexent.ag_tool_instance_t
    ADD COLUMN IF NOT EXISTS is_skill_dependency_only boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN nexent.ag_tool_instance_t.is_skill_dependency_only IS
    'Tool selection was inherited solely from a shared official Skill';
