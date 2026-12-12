-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.ag_tool_instance_t
    ADD COLUMN IF NOT EXISTS is_skill_dependency_only boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN nexent.ag_tool_instance_t.is_skill_dependency_only IS
    'Tool selection was inherited solely from a shared official Skill';
