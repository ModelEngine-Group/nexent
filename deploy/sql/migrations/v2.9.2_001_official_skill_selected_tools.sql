-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.ag_skill_instance_t
    ADD COLUMN IF NOT EXISTS selected_tool_ids integer[];

COMMENT ON COLUMN nexent.ag_skill_instance_t.selected_tool_ids IS
    'Tool IDs explicitly selected for this versioned Skill binding; NULL preserves legacy selection.';
