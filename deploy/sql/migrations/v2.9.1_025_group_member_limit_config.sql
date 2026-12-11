-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

-- Seed the member limit of one user group. The group service reads it from
-- the managed system configuration, whose snapshot is validated against the
-- whole catalog: a catalog key without an active row would stop every service
-- from loading its configuration after the upgrade.
--
-- The row is written only when no active row exists, so a value an
-- administrator has saved is kept when this file runs again. The statements
-- run in one transaction under the lock every writer of this table takes.

BEGIN;

SELECT pg_advisory_xact_lock(hashtext('nexent_system_configuration'));

INSERT INTO nexent.sys_configuration_t (
    configuration_key,
    configuration_value,
    created_by,
    updated_by,
    delete_flag
)
SELECT seed.configuration_key, seed.configuration_value, 'system', 'system', 'N'
FROM (
    VALUES
    ('MAX_GROUP_MEMBERS', '1000'::jsonb)
) AS seed(configuration_key, configuration_value)
WHERE NOT EXISTS (
    SELECT 1
    FROM nexent.sys_configuration_t AS existing
    WHERE existing.configuration_key = seed.configuration_key
      AND existing.delete_flag = 'N'
);

COMMIT;
