-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Normalize legacy Skill sources used by uploads, bundled installations and Agent imports.
UPDATE nexent.ag_skill_info_t
SET source = CASE source
    WHEN '自定义' THEN 'custom'
    WHEN '官方' THEN 'official'
    WHEN '导入' THEN 'import'
END
WHERE source IN ('自定义', '官方', '导入');
