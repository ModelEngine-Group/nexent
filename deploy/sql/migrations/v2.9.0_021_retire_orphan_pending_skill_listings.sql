-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

UPDATE nexent.ag_skill_repository_t AS listing
SET delete_flag = 'Y',
    update_time = CURRENT_TIMESTAMP,
    updated_by = 'system'
WHERE listing.status = 'pending_review'
    AND listing.delete_flag = 'N'
    AND NOT EXISTS (
        SELECT 1
        FROM nexent.ag_skill_info_t AS skill
        WHERE skill.skill_id = listing.skill_id AND skill.delete_flag = 'N'
    );
