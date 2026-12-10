-- Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
-- Add the upgrade import marker column to the system configuration table.
-- Existing rows and rows inserted by later migrations stay unmigrated so the
-- one-time environment import can evaluate them. Only that import may set the
-- marker to migrated; no other writer touches this column.

ALTER TABLE nexent.sys_configuration_t
    ADD COLUMN IF NOT EXISTS env_import_migrated VARCHAR(1) NOT NULL DEFAULT 'N';

COMMENT ON COLUMN nexent.sys_configuration_t.env_import_migrated IS
    'Whether the upgrade environment import already evaluated this key, N unmigrated or Y migrated';

DO $system_configuration_env_import_marker$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'ck_sys_configuration_env_import_migrated'
          AND conrelid = 'nexent.sys_configuration_t'::regclass
    ) THEN
        ALTER TABLE nexent.sys_configuration_t
            ADD CONSTRAINT ck_sys_configuration_env_import_migrated
            CHECK (env_import_migrated IN ('N', 'Y'));
    END IF;
END
$system_configuration_env_import_marker$;
