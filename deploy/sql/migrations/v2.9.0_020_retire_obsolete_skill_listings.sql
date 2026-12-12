-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Keep the newest reusable listing for a live Skill. Preserve retired snapshots for audit.
WITH inactive_listings AS (
    SELECT listing.skill_repository_id,
           skill.skill_id IS NOT NULL AS source_active,
           row_number() OVER (
               PARTITION BY listing.publisher_tenant_id, listing.skill_id
               ORDER BY listing.update_time DESC NULLS LAST, listing.skill_repository_id DESC
           ) AS reuse_rank
    FROM nexent.ag_skill_repository_t AS listing
    LEFT JOIN nexent.ag_skill_info_t AS skill
        ON skill.skill_id = listing.skill_id AND skill.delete_flag = 'N'
    WHERE listing.status = 'not_shared' AND listing.delete_flag = 'N'
)
UPDATE nexent.ag_skill_repository_t AS listing
SET delete_flag = 'Y', update_time = CURRENT_TIMESTAMP, updated_by = 'system'
FROM inactive_listings AS inactive
WHERE listing.skill_repository_id = inactive.skill_repository_id
    AND (NOT inactive.source_active OR inactive.reuse_rank > 1);

-- Retire pending listings whose source Skill was deleted or no longer exists.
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
