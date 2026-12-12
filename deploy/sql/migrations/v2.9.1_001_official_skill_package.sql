-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

ALTER TABLE nexent.ag_skill_info_t ADD COLUMN IF NOT EXISTS official_package jsonb;
COMMENT ON COLUMN nexent.ag_skill_info_t.official_package IS
    'Trusted bundled install identity: canonical package name and SHA-256 of the installed content';

ALTER TABLE nexent.ag_skill_instance_t
    ADD COLUMN IF NOT EXISTS uses_shared_tool_config boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN nexent.ag_skill_instance_t.uses_shared_tool_config IS
    'The Agent version uses a paired explicit Tool instance for this Skill configuration';
