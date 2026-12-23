-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Normalize the legacy upload source stored before the default became custom.
UPDATE nexent.ag_skill_info_t
SET source = 'custom'
WHERE source = '自定义';
